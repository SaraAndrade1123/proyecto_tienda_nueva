import re

from django import forms

from gestor_inventario.models import Proveedor

TOPE = 999_999_999   # nadie maneja más de esto en la caja de una tienda
BASE_MAXIMA = 500_000   # la caja de ventas no abre con más de $500.000 de base
BASE_PAGOS_MAXIMA = 50_000_000   # la de pagos puede traer la plata de la nómina


class PesosField(forms.CharField):
    """
    Pesos colombianos ENTEROS (sin decimales). Acepta lo que la gente escribe de verdad:
    «50000», «50.000», «$ 50.000». Lo que no se acepta: comas, letras o números negativos.
    """

    def __init__(self, *args, minimo=0, maximo=TOPE, **kwargs):
        self.minimo, self.maximo = minimo, maximo
        super().__init__(*args, **kwargs)

    def widget_attrs(self, widget):
        attrs = super().widget_attrs(widget)
        attrs.update({'inputmode': 'numeric', 'autocomplete': 'off', 'data-pesos': ''})
        return attrs

    def to_python(self, value):
        texto = super().to_python(value).replace('$', '').replace(' ', '').replace('\xa0', '')
        if texto in self.empty_values:
            return None
        if len(texto) > 20:
            raise forms.ValidationError('Ese valor es demasiado largo.')
        if texto.startswith('-'):
            raise forms.ValidationError('El valor no puede ser negativo.')
        if ',' in texto:
            raise forms.ValidationError('Escribe el valor en pesos, sin decimales (ej: 50000 o 50.000).')
        # Puntos solo como separador de miles: 50.000 o 1.250.000
        if '.' in texto and not re.fullmatch(r'\d{1,3}(\.\d{3})+', texto):
            raise forms.ValidationError('Escribe el valor en pesos, sin decimales (ej: 50000 o 50.000).')
        texto = texto.replace('.', '')
        if not texto.isdigit():
            raise forms.ValidationError('Escribe solo números.')
        return int(texto)

    def validate(self, value):
        super().validate(value)
        if value is None:
            return
        if value < self.minimo:
            raise forms.ValidationError(f'El valor debe ser mayor o igual a ${self.minimo:,}.'.replace(',', '.'))
        if value > self.maximo:
            raise forms.ValidationError(f'El valor no puede pasar de ${self.maximo:,}.'.replace(',', '.'))


# ============================================================
#  HU_017 · Apertura
# ============================================================
class AperturaForm(forms.Form):
    """Las dos cajas empiezan cada una con su base: la de ventas y la de pagos."""
    base_inicial = PesosField(
        label='Caja de ventas',
        widget=forms.TextInput(attrs={'placeholder': '0', 'autofocus': True, 'data-max': BASE_MAXIMA}),
        maximo=BASE_MAXIMA,
        error_messages={'required': 'Escribe con cuánto empieza la caja de ventas (puede ser 0).'},
    )
    base_pagos = PesosField(
        label='Caja de pagos',
        widget=forms.TextInput(attrs={'placeholder': '0', 'data-max': BASE_PAGOS_MAXIMA}),
        maximo=BASE_PAGOS_MAXIMA, required=False,   # vacía = 0 (no todos los días hay pagos)
    )

    def clean_base_pagos(self):
        return self.cleaned_data.get('base_pagos') or 0


class BasesForm(AperturaForm):
    """Cambiar las bases con la caja abierta (p. ej. se contó mal al abrir o llegó plata para la nómina)."""

    def __init__(self, *args, pagado=0, **kwargs):
        self.pagado = pagado
        super().__init__(*args, **kwargs)
        self.fields['base_inicial'].widget.attrs.pop('autofocus', None)

    def clean_base_pagos(self):
        valor = self.cleaned_data.get('base_pagos') or 0
        if valor < self.pagado:
            raise forms.ValidationError(
                f'Ya se pagaron ${self.pagado:,} de esta caja: la base no puede ser menor.'.replace(',', '.'))
        return valor


# ============================================================
#  Pagos a proveedores (salen del cajón)
# ============================================================
class PagoForm(forms.Form):
    """Pago que sale de la caja de pagos: a un proveedor, un servicio o la nómina."""
    OTRO = 'otro'
    TIPOS = [('proveedor', 'Proveedor'), ('servicio', 'Servicio'), ('nomina', 'Nómina'), ('otro', 'Otro')]
    AYUDA_NOMBRE = {
        'servicio': 'Ej: Luz, agua, internet',
        'nomina': 'Ej: Sara · quincena',
        'otro': 'Ej: arreglo de la nevera',
        'proveedor': 'Ej: Distribuidora del barrio',
    }

    tipo = forms.ChoiceField(choices=TIPOS, initial='proveedor', required=False,
                             error_messages={'invalid_choice': 'Elige qué se pagó.'})
    proveedor = forms.CharField(required=False)   # id de un proveedor activo o «otro» (solo si tipo = proveedor)
    otro_nombre = forms.CharField(label='¿A quién se le pagó?', required=False, max_length=200)
    concepto = forms.CharField(label='Concepto', required=False, max_length=200)
    valor = PesosField(
        label='Valor pagado', minimo=1, maximo=50_000_000,
        error_messages={'required': 'Escribe cuánto se pagó.'},
    )

    def __init__(self, *args, disponible=None, **kwargs):
        self.disponible = disponible
        super().__init__(*args, **kwargs)
        self.proveedores = Proveedor.objects.filter(activo=True).order_by('nombre_empresa')

    def _proveedor_de_la_lista(self):
        valor = (self.cleaned_data.get('proveedor') or '').strip()
        if valor in ('', self.OTRO):
            return valor
        if not valor.isdigit():
            raise forms.ValidationError('Elige un proveedor de la lista.')
        proveedor = self.proveedores.filter(pk=int(valor)).first()
        if proveedor is None:
            raise forms.ValidationError('Ese proveedor no existe o está inactivo.')
        return proveedor

    def clean_tipo(self):
        return self.cleaned_data.get('tipo') or 'proveedor'   # si no dice, es a un proveedor (como antes)

    def clean_proveedor(self):
        if (self.data.get('tipo') or 'proveedor') != 'proveedor':
            return ''   # servicios y nómina no van a la lista de proveedores
        return self._proveedor_de_la_lista()

    def clean(self):
        datos = super().clean()
        tipo = datos.get('tipo')
        proveedor = datos.get('proveedor')
        nombre = (datos.get('otro_nombre') or '').strip()
        if tipo is None or 'proveedor' in self.errors:
            return datos
        if tipo == 'proveedor':
            if proveedor == '':
                self.add_error('proveedor', 'Elige a qué proveedor se le pagó.')
            elif proveedor == self.OTRO and not nombre:
                self.add_error('otro_nombre', 'Escribe a quién se le pagó.')
        elif not nombre:
            textos = {'servicio': 'Escribe qué servicio se pagó.', 'nomina': 'Escribe a quién se le pagó la nómina.'}
            self.add_error('otro_nombre', textos.get(tipo, 'Escribe qué se pagó.'))
        valor = datos.get('valor')
        if valor and self.disponible is not None and valor > self.disponible:
            self.add_error('valor', f'En la caja de pagos solo hay ${max(self.disponible, 0):,}. Revisa el valor o sube la base de la caja de pagos.'.replace(',', '.'))
        return datos

    def proveedor_y_nombre(self):
        proveedor = self.cleaned_data['proveedor']
        if self.cleaned_data['tipo'] != 'proveedor' or proveedor == self.OTRO:
            return None, self.cleaned_data['otro_nombre'].strip()
        return proveedor, proveedor.nombre_empresa


# ============================================================
#  HU_018 · Cierre
# ============================================================
class CierreForm(forms.Form):
    # Las transferencias NO se escriben: salen solas de los cobros del carrito.
    # Una venta que no pasó por el carrito se cuenta como efectivo.
    contado = PesosField(
        label='¿Cuánto hay en la caja de ventas?',
        widget=forms.TextInput(attrs={'placeholder': '0'}),
        error_messages={'required': 'Escribe cuánto contaste en la caja de ventas (puede ser 0).'},
    )
    contado_pagos = PesosField(
        label='¿Cuánto hay en la caja de pagos?',
        widget=forms.TextInput(attrs={'placeholder': '0'}),
        required=False,   # solo se pide si la caja de pagos tuvo plata ese día (ver clean)
    )
    observacion = forms.CharField(
        label='Observación', required=False, max_length=1000,
        widget=forms.Textarea(attrs={'rows': 3}),
    )

    def __init__(self, *args, resumen=None, **kwargs):
        self.resumen = resumen
        super().__init__(*args, **kwargs)

    @property
    def pide_pagos(self):
        """La caja de pagos se cuenta si empezó con plata o si se pagó algo ese día."""
        return bool(self.resumen['base_pagos'] or self.resumen['pagos_proveedor_total'])

    def clean(self):
        datos = super().clean()
        contado = datos.get('contado')
        contado_pagos = datos.get('contado_pagos')
        if contado_pagos is None and 'contado_pagos' not in self.errors:
            if self.pide_pagos:
                self.add_error('contado_pagos', 'Escribe cuánto contaste en la caja de pagos (puede ser 0).')
            else:
                contado_pagos = datos['contado_pagos'] = 0   # caja de pagos sin plata ese día
        if contado is None or contado_pagos is None:
            return datos
        esperado = self.resumen['esperado_ahora']
        diferencia = contado - esperado
        esperado_pagos = self.resumen['esperado_pagos']
        diferencia_pagos = contado_pagos - esperado_pagos
        datos['transferencias'] = 0
        datos['transferencias_total'] = self.resumen['cobros_transferencia']
        datos['esperado'] = esperado
        datos['diferencia'] = diferencia
        datos['diferencia_abs'] = abs(diferencia)
        datos['esperado_pagos'] = esperado_pagos
        datos['diferencia_pagos'] = diferencia_pagos
        datos['diferencia_pagos_abs'] = abs(diferencia_pagos)
        datos['diferencia_total'] = diferencia + diferencia_pagos
        observacion = (datos.get('observacion') or '').strip()
        datos['observacion'] = observacion
        # HU_018, criterio 6: si alguna de las dos cajas no cuadra, hay que explicar por qué
        if (diferencia != 0 or diferencia_pagos != 0) and len(observacion) < 5:
            self.add_error(
                'observacion',
                'Hay sobrante o faltante: cuenta qué pudo pasar (mínimo 5 letras).',
            )
        return datos