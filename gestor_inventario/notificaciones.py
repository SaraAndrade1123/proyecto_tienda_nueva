"""Notificaciones que quedan guardadas en la base de datos.

- avisar(): guarda un aviso desde una vista (por ejemplo, cuando se cobra una venta).
- guardar_mensajes(): guarda los mensajes de Django (messages.success / warning) que
  muestran las vistas, así no hay que tocar cada vista para que salgan en la campanita.
"""
import logging

from django.contrib.messages import constants, get_messages
from django.db import DatabaseError

from .models import Notificacion

logger = logging.getLogger(__name__)

# Por la dirección de la página se sabe de qué parte de la tienda es el aviso
TIPO_POR_RUTA = [
    ('/productos/informacion', 'otro'),
    ('/caja/', 'caja'),
    ('/salidas/', 'salida'),
    ('/inventario/consumo', 'consumo'),
    ('/inventario/proveedores', 'proveedor'),
    ('/productos/', 'producto'),
]

# Solo se guardan los mensajes de cosas que pasaron (bien o con cuidado), no los "intenta de nuevo"
NIVELES = {constants.SUCCESS: 'success', constants.WARNING: 'warning'}


def _nombre(usuario):
    if not usuario or not usuario.is_authenticated:
        return ''
    return (usuario.get_full_name() or usuario.get_username())[:150]


def tipo_de_ruta(ruta):
    for inicio, tipo in TIPO_POR_RUTA:
        if ruta.startswith(inicio):
            return tipo
    return 'otro'


def avisar(usuario, texto, tipo='otro', nivel='success', enlace=''):
    """Guarda un aviso. Si la base falla no se cae la página: solo se anota en el log."""
    try:
        return Notificacion.objects.create(
            tipo=tipo, nivel=nivel, texto=str(texto)[:300], enlace=(enlace or '')[:300],
            usuario=usuario if usuario and usuario.is_authenticated else None,
            usuario_nombre=_nombre(usuario),
        )
    except DatabaseError:
        logger.exception('No se pudo guardar la notificación')
        return None


def guardar_mensajes(request):
    """Pasa a la base los mensajes de esta página (una sola vez por petición)."""
    if getattr(request, '_notificaciones_guardadas', False):
        return
    request._notificaciones_guardadas = True
    if not request.user.is_authenticated:
        return
    ruta = request.path
    if ruta.startswith('/inventario/notificaciones'):
        return
    # Leer los mensajes no los borra de esta página: la plantilla los puede seguir mostrando
    for mensaje in get_messages(request):
        nivel = NIVELES.get(mensaje.level)
        if nivel:
            texto = str(mensaje.message)
            tipo = 'venta' if texto.startswith('Vendiste ') else tipo_de_ruta(ruta)
            avisar(request.user, texto, tipo, nivel, request.get_full_path())