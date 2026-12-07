from django import template
import logging

from django.db import DatabaseError
from django.db.models import Exists, OuterRef

from productos.models import Producto
from gestor_inventario.models import Notificacion
from gestor_inventario.notificaciones import guardar_mensajes

register = template.Library()
logger = logging.getLogger(__name__)

POCAS_UNIDADES = 5  # igual que en la lista de productos


def con_leida(qs, usuario):
    """Le pone a cada aviso si este usuario ya lo leyó."""
    leidas = Notificacion.leida_por.through.objects.filter(notificacion=OuterRef('pk'), user=usuario)
    return qs.annotate(leida=Exists(leidas))


def avisos_stock():
    activos = Producto.objects.filter(activo=True, existencias__lte=POCAS_UNIDADES)
    return {
        'agotados': activos.filter(existencias__lte=0).count(),
        'pocos': activos.filter(existencias__gt=0).count(),
        'lista': list(activos.order_by('existencias', 'nombre').values('id', 'nombre', 'existencias')[:4]),
    }


@register.simple_tag(takes_context=True)
def campana(context):
    """Datos de la campanita del menú: guarda los mensajes de esta página y trae los últimos avisos."""
    request = context.get('request')
    if not request or not request.user.is_authenticated:
        return None
    usuario = request.user
    try:
        guardar_mensajes(request)
        visibles = Notificacion.objects.para(usuario)
        datos = {
            'no_leidas': visibles.exclude(leida_por=usuario).count(),
            'ultimas': list(con_leida(visibles, usuario)[:5]),
            'stock': avisos_stock() if (usuario.is_staff or usuario.is_superuser) else None,
        }
    except DatabaseError:
        # Por ejemplo, si todavía no se ejecutó «python manage.py migrate»: la página igual carga
        logger.exception('No se pudieron leer las notificaciones')
        return None
    datos['stock_total'] = (datos['stock']['agotados'] + datos['stock']['pocos']) if datos['stock'] else 0
    return datos


@register.filter
def icono_tipo(tipo):
    return {
        'venta': 'fa-cash-register', 'caja': 'fa-vault', 'consumo': 'fa-basket-shopping',
        'salida': 'fa-arrow-right-from-bracket', 'producto': 'fa-box', 'proveedor': 'fa-truck',
    }.get(tipo, 'fa-bell')