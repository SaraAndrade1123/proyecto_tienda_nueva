from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone
from django.utils.formats import date_format


def _plata(valor):
    return f'${int(valor or 0):,}'.replace(',', '.')


class CajaQuerySet(models.QuerySet):
    """Ni el update() ni el delete() masivos pueden tocar una caja que ya se cerró."""

    def update(self, **campos):
        if self.filter(estado=CajaDiaria.CERRADA).exists():
            raise ValidationError('Una caja cerrada no se puede modificar.')
        return super().update(**campos)

    def delete(self):
        if self.filter(estado=CajaDiaria.CERRADA).exists():
            raise ValidationError('Una caja cerrada no se puede borrar.')
        return super().delete()


class CajaDiaria(models.Model):
    """
    HU_017 / HU_018: una fila por día.
    Se crea al ABRIR la caja (con la base en efectivo) y al CERRAR se le guarda el resumen del día
    tal como estaba en ese momento: ventas, consumos, salidas y pagos a proveedores.
    Esta app solo LEE las tablas de las otras apps (Transaccion, ConsumoPersonal, SalidaProducto);
    lo único propio son esta tabla y PagoProveedor.
    """
    ABIERTA = 'abierta'
    CERRADA = 'cerrada'
    ESTADOS = [(ABIERTA, 'Abierta'), (CERRADA, 'Cerrada')]

    CUADRA = 'cuadra'
    SOBRANTE = 'sobrante'
    FALTANTE = 'faltante'
    RESULTADOS = [(CUADRA, 'Cuadró'), (SOBRANTE, 'Sobrante'), (FALTANTE, 'Faltante')]

    # ---------- Apertura ----------
    fecha = models.DateField('Día', unique=True, default=timezone.localdate)
    # Hay dos cajas: la de VENTAS (entra lo vendido en efectivo) y la de PAGOS (de ahí salen los pagos a
    # proveedores, servicios y nómina). Cada una empieza con su propia base y se cuenta aparte al cerrar.
    base_inicial = models.PositiveIntegerField('Base de la caja de ventas')
    base_pagos = models.PositiveIntegerField('Base de la caja de pagos', default=0)
    abierta_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='cajas_abiertas',
    )
    abierta_por_nombre = models.CharField('Abierta por', max_length=150, blank=True)
    abierta_en = models.DateTimeField('Abierta el', default=timezone.now, editable=False)
    estado = models.CharField(max_length=10, choices=ESTADOS, default=ABIERTA, db_index=True)

    # ---------- Resumen guardado al cerrar ("foto" del día) ----------
    ventas_total = models.PositiveBigIntegerField('Total vendido', default=0)
    ventas_cantidad = models.PositiveIntegerField('Número de ventas', default=0)
    ventas_unidades = models.PositiveIntegerField('Unidades vendidas', default=0)
    transferencias = models.PositiveBigIntegerField('Ventas por transferencia', default=0)

    consumos_total = models.PositiveBigIntegerField('Consumos personales', default=0)
    consumos_cantidad = models.PositiveIntegerField('Número de consumos', default=0)

    salidas_perdida_total = models.PositiveBigIntegerField('Salidas sin cambio (pérdida)', default=0)
    salidas_perdida_unidades = models.PositiveIntegerField('Unidades perdidas', default=0)
    salidas_cambio_total = models.PositiveBigIntegerField('Salidas con cambio del proveedor', default=0)
    salidas_cantidad = models.PositiveIntegerField('Número de salidas', default=0)

    pagos_proveedor_total = models.PositiveBigIntegerField('Pagos (proveedores, servicios y nómina)', default=0)
    pagos_proveedor_cantidad = models.PositiveIntegerField('Número de pagos', default=0)

    # Caja de ventas (puede quedar negativo en cajas viejas, por eso no es Positive)
    esperado = models.BigIntegerField('Esperado en la caja de ventas', default=0)
    contado = models.PositiveBigIntegerField('Contado en la caja de ventas', null=True, blank=True)
    diferencia = models.BigIntegerField('Diferencia en la caja de ventas', null=True, blank=True)
    resultado = models.CharField('Caja de ventas', max_length=10, choices=RESULTADOS, blank=True, db_index=True)
    # Caja de pagos (en las cajas de antes de separarlas queda vacío)
    esperado_pagos = models.BigIntegerField('Esperado en la caja de pagos', default=0)
    contado_pagos = models.PositiveBigIntegerField('Contado en la caja de pagos', null=True, blank=True)
    diferencia_pagos = models.BigIntegerField('Diferencia en la caja de pagos', null=True, blank=True)
    resultado_pagos = models.CharField('Caja de pagos', max_length=10, choices=RESULTADOS, blank=True)
    observacion = models.TextField('Observación', blank=True)

    cerrada_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='cajas_cerradas',
    )
    cerrada_por_nombre = models.CharField('Cerrada por', max_length=150, blank=True)
    cerrada_en = models.DateTimeField('Cerrada el', null=True, blank=True)

    # Lo que se guarda al cerrar y se borra si la caja se vuelve a abrir
    CAMPOS_RESUMEN = (
        'ventas_total', 'ventas_cantidad', 'ventas_unidades', 'transferencias',
        'consumos_total', 'consumos_cantidad',
        'salidas_perdida_total', 'salidas_perdida_unidades', 'salidas_cambio_total', 'salidas_cantidad',
        'pagos_proveedor_total', 'pagos_proveedor_cantidad',
    )
    # Cada vez que se vuelve a abrir queda una línea que empieza así en la observación
    MARCA_REABIERTA = 'Reabierta el '

    objects = CajaQuerySet.as_manager()

    class Meta:
        verbose_name = 'Caja diaria'
        verbose_name_plural = 'Cajas diarias'
        ordering = ['-fecha']

    def __str__(self):
        return f'Caja del {self.fecha:%d/%m/%Y} ({self.get_estado_display()})'

    # ---------- Reglas ----------
    def save(self, *args, **kwargs):
        # Una vez cerrada en la base de datos, ya nadie la puede cambiar (HU_018, criterio 8)
        if not self._state.adding:
            estado_guardado = type(self).objects.filter(pk=self.pk).values_list('estado', flat=True).first()
            if estado_guardado == self.CERRADA:
                raise ValidationError('Una caja cerrada no se puede modificar.')
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.estado == self.CERRADA:
            raise ValidationError('Una caja cerrada no se puede borrar.')
        return super().delete(*args, **kwargs)

    @property
    def esta_abierta(self):
        return self.estado == self.ABIERTA

    @property
    def veces_reabierta(self):
        return sum(1 for linea in self.observacion.splitlines() if linea.startswith(self.MARCA_REABIERTA))

    def reabrir(self, usuario, motivo=''):
        """
        Vuelve a abrir la caja de HOY después de cerrarla (por ejemplo, llegó un cliente justo al cerrar).
        Las dos cajas vuelven al valor que tenían antes de cerrar (su base más lo que entró o salió en el día):
        se borra solo el conteo y el resumen del cierre, y al cerrarla otra vez se cuenta el dinero de nuevo.
        Para que no se pierda lo que pasó, en la observación queda una línea con el cierre anterior.
        Las cajas de días anteriores no se pueden volver a abrir.
        """
        if self.estado != self.CERRADA:
            raise ValidationError('La caja ya está abierta.')
        if self.fecha != timezone.localdate():
            raise ValidationError('Solo se puede volver a abrir la caja de hoy.')

        ahora = timezone.localtime()
        dia = date_format(ahora, 'j \\d\\e F')
        hora = date_format(ahora, 'g:i a')
        nombre = usuario.get_full_name() or usuario.get_username()
        def como(resultado, diferencia):
            if resultado == self.CUADRA:
                return 'cuadró'
            if resultado == self.SOBRANTE:
                return 'sobraron ' + _plata(abs(diferencia or 0))
            return 'faltaron ' + _plata(abs(diferencia or 0))

        linea = (f'{self.MARCA_REABIERTA}{dia} a las {hora} por {nombre}. '
                 f'En el cierre anterior, en la caja de ventas se contaron {_plata(self.contado)} y '
                 f'{como(self.resultado, self.diferencia)}')
        if self.contado_pagos is not None:
            linea += (f'; en la caja de pagos se contaron {_plata(self.contado_pagos)} y '
                      f'{como(self.resultado_pagos, self.diferencia_pagos)}')
        linea += '.'
        motivo = ' '.join((motivo or '').split())[:120].rstrip('.')
        if motivo:
            linea += f' Motivo: {motivo}.'

        campos = {campo: 0 for campo in self.CAMPOS_RESUMEN}
        campos.update(
            estado=self.ABIERTA,
            observacion='\n'.join(t for t in (self.observacion.strip(), linea) if t),
            esperado=0, contado=None, diferencia=None, resultado='',
            esperado_pagos=0, contado_pagos=None, diferencia_pagos=None, resultado_pagos='',
            cerrada_por=None, cerrada_por_nombre='', cerrada_en=None,
        )
        # Se salta a propósito el bloqueo de «caja cerrada no se modifica»: es la única forma de abrirla otra vez
        cambiadas = models.QuerySet.update(type(self).objects.filter(pk=self.pk, estado=self.CERRADA), **campos)
        if not cambiadas:
            raise ValidationError('La caja ya está abierta.')
        self.refresh_from_db()

    def borrar_para_pruebas(self):
        """
        SOLO para el modo de pruebas (CAJA_MODO_PRUEBAS = True en settings): borra esta caja,
        abierta o cerrada, junto con sus pagos a proveedores, para poder abrirla y cerrarla otra vez.
        Las ventas y los cobros del día NO se tocan (son de otras tablas y siguen contando).
        """
        from django.db import transaction
        with transaction.atomic():
            PagoProveedor.objects.filter(caja_id=self.pk).delete()
            # Se salta a propósito el bloqueo de «caja cerrada no se borra»
            models.QuerySet.delete(CajaDiaria.objects.filter(pk=self.pk))

    @property
    def ventas_efectivo(self):
        return self.ventas_total - self.transferencias

    @property
    def diferencia_abs(self):
        return abs(self.diferencia or 0)

    @property
    def diferencia_pagos_abs(self):
        return abs(self.diferencia_pagos or 0)

    @property
    def tiene_caja_pagos(self):
        """Las cajas de antes de separar ventas y pagos no tienen conteo de la caja de pagos."""
        return self.contado_pagos is not None or self.base_pagos > 0

    @property
    def resultado_general(self):
        """Cuadra solo si cuadran las dos; si no, lo que dé la suma de las diferencias."""
        if not self.resultado:
            return ''
        if self.resultado_pagos in ('', self.CUADRA) and self.resultado == self.CUADRA:
            return self.CUADRA
        total = (self.diferencia or 0) + (self.diferencia_pagos or 0)
        return self.SOBRANTE if total > 0 else self.FALTANTE

    @staticmethod
    def resultado_de(diferencia):
        if diferencia == 0:
            return CajaDiaria.CUADRA
        return CajaDiaria.SOBRANTE if diferencia > 0 else CajaDiaria.FALTANTE


class PagoProveedor(models.Model):
    """
    Dinero que sale de la CAJA DE PAGOS ese día: a un proveedor, un servicio (luz, agua, internet…)
    o la nómina. Se guarda el nombre como texto para que el historial no cambie si editan o borran el proveedor.
    (La tabla se sigue llamando PagoProveedor para no cambiar lo que ya está guardado.)
    """
    PROVEEDOR = 'proveedor'
    SERVICIO = 'servicio'
    NOMINA = 'nomina'
    OTRO = 'otro'
    TIPOS = [(PROVEEDOR, 'Proveedor'), (SERVICIO, 'Servicio'), (NOMINA, 'Nómina'), (OTRO, 'Otro')]

    caja = models.ForeignKey(CajaDiaria, on_delete=models.PROTECT, related_name='pagos')
    tipo = models.CharField('Tipo de pago', max_length=10, choices=TIPOS, default=PROVEEDOR)
    proveedor = models.ForeignKey(
        'gestor_inventario.Proveedor', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='pagos_caja',
    )
    proveedor_nombre = models.CharField('A quién se le pagó', max_length=200)
    concepto = models.CharField('Concepto', max_length=200, blank=True)
    valor = models.PositiveIntegerField('Valor pagado')
    registrado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='pagos_caja_registrados',
    )
    registrado_por_nombre = models.CharField('Registrado por', max_length=150, blank=True)
    creado_en = models.DateTimeField('Registrado el', default=timezone.now, editable=False)

    class Meta:
        verbose_name = 'Pago'
        verbose_name_plural = 'Pagos'
        ordering = ['creado_en', 'id']

    def __str__(self):
        return f'{self.proveedor_nombre} · ${self.valor:,}'.replace(',', '.')

    def _caja_abierta(self):
        # Se pregunta a la base de datos (no al objeto en memoria) por si la cerraron hace un momento
        return CajaDiaria.objects.filter(pk=self.caja_id, estado=CajaDiaria.ABIERTA).exists()

    def save(self, *args, **kwargs):
        if not self._caja_abierta():
            raise ValidationError('La caja de ese día ya se cerró; no se pueden cambiar sus pagos.')
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if not self._caja_abierta():
            raise ValidationError('La caja de ese día ya se cerró; no se pueden borrar sus pagos.')
        return super().delete(*args, **kwargs)


# ============================================================
#  COBROS DEL CARRITO (lista de productos)
# ============================================================
class CobroQuerySet(models.QuerySet):
    """Igual que las ventas: un cobro guardado no se cambia ni se borra."""

    def update(self, **campos):
        raise ValidationError('Los cobros registrados no se pueden modificar.')

    def delete(self):
        raise ValidationError('Los cobros registrados no se pueden borrar.')


class Cobro(models.Model):
    """
    Un cobro = un carrito pagado. Junta las ventas (Transaccion) que se cobraron juntas y dice
    cómo se pagaron: todo en efectivo, todo por transferencia o una parte de cada uno.
    La tabla de ventas no se toca: la unión se guarda en CobroItem.
    """
    EFECTIVO = 'efectivo'
    TRANSFERENCIA = 'transferencia'
    MIXTO = 'mixto'
    METODOS = [(EFECTIVO, 'Efectivo'), (TRANSFERENCIA, 'Transferencia'), (MIXTO, 'Efectivo y transferencia')]

    metodo = models.CharField('Cómo pagó', max_length=15, choices=METODOS)
    total = models.PositiveBigIntegerField('Total')
    # Lo que de verdad queda en el cajón (si pagó con un billete grande, ya sin el vuelto)
    efectivo = models.PositiveBigIntegerField('Efectivo', default=0)
    transferencia = models.PositiveBigIntegerField('Transferencia', default=0)
    recibido = models.PositiveBigIntegerField('Con cuánto pagó', null=True, blank=True)
    vuelto = models.PositiveBigIntegerField('Vuelto', default=0)
    registrado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='cobros_registrados',
    )
    registrado_por_nombre = models.CharField('Registrado por', max_length=150, blank=True)
    creado_en = models.DateTimeField('Cobrado el', default=timezone.now, editable=False, db_index=True)

    objects = CobroQuerySet.as_manager()

    class Meta:
        verbose_name = 'Cobro'
        verbose_name_plural = 'Cobros'
        ordering = ['-creado_en', '-id']

    def __str__(self):
        return f'Cobro #{self.pk} · ${self.total:,} ({self.get_metodo_display()})'.replace(',', '.')

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError('Los cobros registrados no se pueden modificar.')
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError('Los cobros registrados no se pueden borrar.')


class CobroItem(models.Model):
    """Une cada venta con el cobro en que se pagó (una venta solo puede estar en un cobro)."""
    cobro = models.ForeignKey(Cobro, on_delete=models.PROTECT, related_name='items')
    transaccion = models.OneToOneField(
        'productos.Transaccion', on_delete=models.PROTECT, related_name='cobro_item',
    )

    class Meta:
        verbose_name = 'Venta del cobro'
        verbose_name_plural = 'Ventas del cobro'

    def __str__(self):
        return f'{self.cobro} -> {self.transaccion}'