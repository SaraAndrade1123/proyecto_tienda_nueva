from django.db import models
from django.utils import timezone
from django.conf import settings

from cloudinary.models import CloudinaryField
from productos.models import Producto

class Proveedor(models.Model):
    nombre_empresa = models.CharField(max_length=200, verbose_name="Nombre de la empresa / Razón Social", default='')
    nit = models.CharField(max_length=20, unique=True, verbose_name="NIT")
    contacto_nombre = models.CharField(max_length=150, verbose_name="Nombre del contacto", default='')
    telefono = models.CharField(max_length=20, verbose_name="Teléfono", default='')
    email = models.EmailField(verbose_name="Correo electrónico", default='')
    direccion = models.CharField(max_length=250, blank=True, null=True, verbose_name="Dirección")
    activo = models.BooleanField(default=True, verbose_name="Proveedor Activo")
    fecha_registro = models.DateTimeField(auto_now_add=True)
    proxima_visita = models.DateField(null=True, blank=True, verbose_name="Próxima visita")

    # Cómo se le hace el pedido: viene el vendedor, por WhatsApp o por la página del proveedor
    VISITA = 'visita'
    WHATSAPP = 'whatsapp'
    PAGINA = 'pagina'
    FORMAS_PEDIDO = [
        (VISITA, 'Viene el vendedor'),
        (WHATSAPP, 'Por WhatsApp'),
        (PAGINA, 'Por la página'),
    ]
    forma_pedido = models.CharField(max_length=10, choices=FORMAS_PEDIDO, default=VISITA, verbose_name="Forma de pedido")
    pagina_pedidos = models.URLField(blank=True, default='', verbose_name="Página para hacer pedidos")

    # Horario aproximado en que llega la entrega (no es fijo)
    entrega_desde = models.TimeField(null=True, blank=True, verbose_name="Entrega desde")
    entrega_hasta = models.TimeField(null=True, blank=True, verbose_name="Entrega hasta")

    def __str__(self):
        return self.nombre_empresa


class DiaFijoProveedor(models.Model):
    """Pareja fija de cada semana: el día que se hace el pedido y el día que llega. Ej. lunes pide, martes entrega."""
    DIAS = [
        (0, 'Lunes'), (1, 'Martes'), (2, 'Miércoles'), (3, 'Jueves'),
        (4, 'Viernes'), (5, 'Sábado'), (6, 'Domingo'),
    ]

    proveedor = models.ForeignKey(Proveedor, on_delete=models.CASCADE, related_name='dias_fijos')
    dia_pedido = models.PositiveSmallIntegerField(choices=DIAS)
    dia_entrega = models.PositiveSmallIntegerField(choices=DIAS)

    class Meta:
        ordering = ['dia_pedido', 'dia_entrega']

    def __str__(self):
        return f"{self.proveedor.nombre_empresa}: pide {self.get_dia_pedido_display()}, entrega {self.get_dia_entrega_display()}"

class VisitaProveedor(models.Model):
    PEDIDO = 'pedido'
    ENTREGA = 'entrega'
    TIPOS = [
        (PEDIDO, 'Pedido'),
        (ENTREGA, 'Entrega'),
    ]

    proveedor = models.ForeignKey(
        Proveedor,
        on_delete=models.CASCADE,
        related_name='visitas',
    )
    fecha = models.DateField()
    tipo = models.CharField(max_length=10, choices=TIPOS, default=ENTREGA)

    class Meta:
        ordering = ['fecha']

    def __str__(self):
        return f"{self.proveedor.nombre_empresa} - {self.fecha} ({self.get_tipo_display()})"

class Perfil(models.Model):
    '''
    Datos adicionales del usuario (foto de perfil).
    '''
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='perfil',
    )
    foto = models.ImageField(upload_to='perfiles/', blank=True, null=True)

    def __str__(self):
        return f"Perfil de {self.user}"

class ImagenCarrusel(models.Model):
    imagen = models.ImageField(upload_to='carrusel/')
    orden = models.PositiveIntegerField(default=0)
    fecha_creacion = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['orden']

    def save(self, *args, **kwargs):
        if not self.pk and not self.orden:
            ultimo = ImagenCarrusel.objects.order_by('-orden').first()
            self.orden = (ultimo.orden + 1) if ultimo else 1
        super().save(*args, **kwargs)

class ConsumoPersonal(models.Model):

    class Personas(models.TextChoices):
        HOGAR = 'Hogar', 'Hogar'
        CARLOS = 'Carlos', 'Carlos'
        MARINA = 'Marina', 'Marina'
        FERNANDO = 'Fernando', 'Fernando'
        OSCAR = 'Oscar', 'Oscar'
        SARA = 'Sara','Sara' 

    fecha = models.DateField(default=timezone.localdate, verbose_name='Fecha del consumo')

    persona = models.CharField(
        max_length=50, choices=Personas.choices, default=Personas.HOGAR, verbose_name='Persona'
    )

    total = models.IntegerField( default=0, verbose_name='Total')

    activo=models.BooleanField(default=True, verbose_name='Activo (Soft Delete)')
    creado_en = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Consumo personal'
        verbose_name_plural = 'Consumos personales'
        ordering = ['-fecha', '-id']

    def __str__(self):
        return f'Consumo #{self.id} - {self.persona} - {self.fecha} - ${self.total}' 

class DetalleConsumo(models.Model):

    consumo = models.ForeignKey(ConsumoPersonal, related_name='detalles', on_delete=models.CASCADE)

    producto = models.ForeignKey(Producto, on_delete=models.PROTECT)

    cantidad = models.PositiveIntegerField(verbose_name='Cantidad')

    precio_unitario = models.IntegerField(verbose_name='Precio al momento del registro')
    subtotal = models.IntegerField(verbose_name='Subtotal')

    def __str__(self):
        return f'{self.producto.nombre} * {self.cantidad}'

class NotificacionQuerySet(models.QuerySet):
    def para(self, usuario):
        """Lo que ve cada quien: el administrador ve todo, los demás solo lo que hicieron ellos."""
        qs = self.exclude(oculta_para=usuario)
        if not (usuario.is_staff or usuario.is_superuser):
            qs = qs.filter(usuario=usuario)
        return qs

    def sin_leer(self, usuario):
        return self.para(usuario).exclude(leida_por=usuario)


class Notificacion(models.Model):
    """Aviso que queda guardado: lo que pasó en la tienda, quién lo hizo y cuándo."""

    TIPOS = [
        ('venta', 'Ventas'),
        ('caja', 'Caja'),
        ('consumo', 'Consumos'),
        ('salida', 'Salidas'),
        ('producto', 'Productos'),
        ('proveedor', 'Proveedores'),
        ('otro', 'Otros'),
    ]
    NIVELES = [
        ('success', 'Bien'),
        ('warning', 'Atención'),
        ('error', 'Error'),
    ]

    tipo = models.CharField('Tipo', max_length=15, choices=TIPOS, default='otro', db_index=True)
    nivel = models.CharField('Nivel', max_length=10, choices=NIVELES, default='success')
    texto = models.CharField('Aviso', max_length=300)
    enlace = models.CharField('Enlace', max_length=300, blank=True)
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='notificaciones_hechas', verbose_name='Hecho por',
    )
    usuario_nombre = models.CharField('Hecho por', max_length=150, blank=True)
    creada = models.DateTimeField('Fecha', default=timezone.now, db_index=True)
    leida_por = models.ManyToManyField(settings.AUTH_USER_MODEL, blank=True, related_name='notificaciones_leidas')
    oculta_para = models.ManyToManyField(settings.AUTH_USER_MODEL, blank=True, related_name='notificaciones_ocultas')

    objects = NotificacionQuerySet.as_manager()

    class Meta:
        verbose_name = 'Notificación'
        verbose_name_plural = 'Notificaciones'
        ordering = ['-creada', '-id']

    def __str__(self):
        return f'{self.get_tipo_display()}: {self.texto}'