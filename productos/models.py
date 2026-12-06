from decimal import Decimal
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models.functions import Lower
from django.utils import timezone

class Categoria(models.Model):

    nombre = models.CharField(
        max_length=100,
        unique=True
    )

    class Meta:
        verbose_name = 'Categoría'
        verbose_name_plural = 'Categorías'
        ordering = ['nombre']

    def __str__(self):
        return self.nombre


class Producto(models.Model):

    # Una sola opción por unidad. El singular o plural lo pone presentacion()
    UNIDADES_CHOICES = [
        ('Unidad', 'Unidades (und)'),
        ('Gramos', 'Gramos (g)'),
        ('Kg', 'Kilogramos (kg)'),
        ('Mililitros', 'Mililitros (ml)'),
        ('Litros', 'Litros (L)'),
        ('Libras', 'Libras (lb)'),
        ('Onzas', 'Onzas (oz)'),
        ('Metro', 'Metros (m)'),
        ('Centímetros', 'Centímetros (cm)'),
        ('Milímetros', 'Milímetros (mm)'),
        ('Par', 'Pares'),
        ('Docena', 'Docenas'),
    ]

    # Cómo se escribe cada unidad con 1 y con varios
    NOMBRES_UNIDAD = {
        'Unidad': ('unidad', 'unidades'),
        'Gramos': ('gramo', 'gramos'),
        'Kg': ('kg', 'kg'),
        'Mililitros': ('mililitro', 'mililitros'),
        'Litros': ('litro', 'litros'),
        'Libras': ('libra', 'libras'),
        'Onzas': ('onza', 'onzas'),
        'Metro': ('metro', 'metros'),
        'Centímetros': ('centímetro', 'centímetros'),
        'Milímetros': ('milímetro', 'milímetros'),
        'Par': ('par', 'pares'),
        'Docena': ('docena', 'docenas'),
    }

    nombre = models.CharField(
        max_length=200
    )

    precio_unitario = models.DecimalField(
        max_digits=10,
        decimal_places=0
    )

    # Lo que trae cada producto (500 gramos, 1 unidad...). Mínimo 1
    cantidad = models.PositiveIntegerField(
        validators=[MinValueValidator(1)]
    )

    # Cuántos hay en la tienda. Nunca negativo
    existencias = models.PositiveIntegerField()

    imagen = models.ImageField(
        upload_to='productos/',
        null=True,
        blank=True
    )

    descripcion = models.TextField(
        blank=True
    )

    unidad_medida = models.CharField(
        max_length=20,
        choices=UNIDADES_CHOICES,
        default='Unidad'
    )

    categoria = models.ForeignKey(
        Categoria,
        on_delete=models.PROTECT,
        related_name='productos',
        null=True,
        blank=True
    )

    # Suspendido (False): no sale en el catálogo ni en la lista y no se puede vender.
    # No se borra nada: sus consumos, salidas y ventas quedan guardados. Se reactiva cuando se quiera.
    activo = models.BooleanField(default=True)
    
    class Meta:
        # Siempre en orden alfabético (sin importar mayúsculas): lista, catálogo y admin
        ordering = [Lower('nombre')]

    def __str__(self):
        return self.nombre

    def presentacion(self):
        # Ej: "1 unidad", "30 unidades", "500 gramos", "2 pares", "1 kg"
        singular, plural = self.NOMBRES_UNIDAD.get(
            self.unidad_medida,
            (self.unidad_medida.lower(), self.unidad_medida.lower())
        )
        return f'{self.cantidad} {singular if self.cantidad == 1 else plural}'


class TransaccionQuerySet(models.QuerySet):

 
    def update(self, **campos):
        raise ValidationError('Las transacciones registradas no se pueden modificar.')
 
    def delete(self):
        raise ValidationError('Las transacciones registradas no se pueden borrar.')
 
 
class Transaccion(models.Model):
   
 
    # Número único de la transacción. Lo asigna la base de datos sola: 1, 2, 3...
    id_transaccion = models.BigAutoField(primary_key=True)
 
    # Nombre del producto TAL COMO ESTABA al vender (es texto copiado, no un enlace).
    nom_producto = models.CharField(max_length=200)
 
    # Fecha y hora exactas (con segundos) en que se registró. Se llena sola; no se escribe a mano.
    fecha_hora = models.DateTimeField(default=timezone.now, editable=False, db_index=True)
 
    # Cuántas unidades se vendieron (entero de 0 en adelante; la vista exige 1 o más).
    cantidad = models.PositiveIntegerField()
 
    # Precio de UNA unidad en el momento de la venta.
    precio = models.DecimalField(max_digits=10, decimal_places=0)
 
    # precio × cantidad. Lo calcula save(); nadie lo escribe a mano.
    total = models.DecimalField(max_digits=12, decimal_places=0, editable=False)
 
    objects = TransaccionQuerySet.as_manager()
 
    class Meta:
        verbose_name = 'Transacción'
        verbose_name_plural = 'Transacciones'
        # La más reciente primero (y si dos caen en el mismo instante, la de número mayor).
        ordering = ['-fecha_hora', '-id_transaccion']
 
    def save(self, *args, **kwargs):
        # Solo se permite CREAR. Si la fila ya existe en la base de datos, no se toca.
        if not self._state.adding:
            raise ValidationError('Las transacciones registradas no se pueden modificar.')
 
        # El total lo calcula el modelo (precio guardado × cantidad). Decimal(str(...)) evita
        # errores de redondeo y funciona aunque alguien pase el precio como texto o como float.
        self.total = Decimal(str(self.precio)) * int(self.cantidad)
        super().save(*args, **kwargs)
 
    def delete(self, *args, **kwargs):
        raise ValidationError('Las transacciones registradas no se pueden borrar.')
 
    def __str__(self):
        return f'#{self.id_transaccion} · {self.cantidad} x {self.nom_producto} ({self.fecha_hora:%d/%m/%Y %H:%M:%S})'