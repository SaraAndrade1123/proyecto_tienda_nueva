import json
import logging

from datetime import timedelta

from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.views.decorators.http import require_POST
from django.http import HttpResponse, JsonResponse
from django.contrib.auth.decorators import login_required, user_passes_test
from django.db import transaction
from django.db.models import Q, Sum, Count, F
from django.db.models.functions import Lower
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme, urlencode
from django.core.paginator import Paginator
from django.contrib import messages

from django.utils.dateparse import parse_date, parse_time

from .models import (Proveedor, VisitaProveedor, DiaFijoProveedor, ImagenCarrusel, ConsumoPersonal, DetalleConsumo, Notificacion)
from .templatetags.campana import con_leida, POCAS_UNIDADES
from .notificaciones import avisar
from productos.models import Producto, Categoria
from accounts.views import es_superadmin as es_admin

logger = logging.getLogger(__name__)

# =========================================================

@login_required
def informacion_tienda(request):
    imagenes = ImagenCarrusel.objects.all()

    if request.method == 'POST':
        accion = request.POST.get('accion')

        if accion == 'agregar':
            imagenes_subidas = request.FILES.getlist('imagenes')

            if imagenes_subidas:
                for img in imagenes_subidas:
                    ImagenCarrusel.objects.create(imagen=img)

                messages.success(request, 'Imagenes subidas correctamente.')
            else:
                messages.error(request, 'No se selecciono ninguna imagen.')

            return redirect('informacion_tienda')

        elif accion == 'eliminar':
            imagen_id = request.POST.get('imagen_id')
            imagen = get_object_or_404(ImagenCarrusel, id=imagen_id)
            imagen.delete()

            messages.success(request, 'Imagen eliminada correctamente')

            return redirect('informacion_tienda')

        elif accion == 'mover':
            imagen_id = request.POST.get('imagen_id')
            direccion = request.POST.get('direccion')
            imagen_actual = get_object_or_404(ImagenCarrusel, id=imagen_id)

            if direccion == 'izquierda':
                imagen_vecina = ImagenCarrusel.objects.filter(orden__lt=imagen_actual.orden).order_by('-orden').first()
            else:
                imagen_vecina = ImagenCarrusel.objects.filter(orden__gt=imagen_actual.orden).order_by('orden').first()

            if imagen_vecina:
                orden_actual = imagen_actual.orden
                orden_vecina = imagen_vecina.orden

                imagen_actual.orden = orden_vecina
                imagen_vecina.orden = orden_actual

                imagen_actual.save()
                imagen_vecina.save()

            return redirect('informacion_tienda')

    # Diccionario
    context = {
        'imagenes': imagenes
    }
    return render(request, 'informacion.html', context)



def home(request):
    return render(request, 'home.html')

@login_required
def acerda_de(request):
    return render(request, 'acerca-de.html')

# =========================================================

TIPOS_VISITA_VALIDOS = {valor for valor, _ in VisitaProveedor.TIPOS}


def _tipo_valido(valor):
    """Devuelve el tipo recibido si es válido; si no, 'entrega' por defecto."""
    return valor if valor in TIPOS_VISITA_VALIDOS else VisitaProveedor.ENTREGA


class _VisitaFija:
    """Visita que sale de los días fijos del proveedor (no se guarda, se calcula)."""
    fijo = True

    def __init__(self, proveedor, fecha, tipo):
        self.proveedor = proveedor
        self.fecha = fecha
        self.tipo = tipo
        self.id = f"f{proveedor.id}{fecha:%m%d}{tipo[0]}"

    def get_tipo_display(self):
        return 'Pedido' if self.tipo == VisitaProveedor.PEDIDO else 'Entrega'


DIAS_ADELANTE = 14  # cuántos días hacia adelante se calculan los días fijos


def _preparar(queryset, hoy):
    """
    Convierte el queryset en lista y le agrega a cada proveedor:
    - proximas_visitas: visitas agendadas y las de sus días fijos, con fecha >= hoy, ordenadas.
    - siguiente_visita: la primera de ellas, o None.
    - visitas_hoy: las visitas cuya fecha es hoy.
    - tiene_visita_hoy: True si el proveedor llega hoy.
    """
    lista = list(queryset)
    for proveedor in lista:
        proximas = [v for v in proveedor.visitas.all() if v.fecha >= hoy]
        ya = {(v.fecha, v.tipo) for v in proximas}
        for dia in proveedor.dias_fijos.all():
            for i in range(DIAS_ADELANTE):
                fecha = hoy + timedelta(days=i)
                for tipo, semana in ((VisitaProveedor.PEDIDO, dia.dia_pedido), (VisitaProveedor.ENTREGA, dia.dia_entrega)):
                    if fecha.weekday() == semana and (fecha, tipo) not in ya:
                        ya.add((fecha, tipo))
                        proximas.append(_VisitaFija(proveedor, fecha, tipo))
        # el mismo día va primero el pedido y después la entrega
        proximas.sort(key=lambda v: (v.fecha, v.tipo != VisitaProveedor.PEDIDO))
        proveedor.proximas_visitas = proximas
        proveedor.siguiente_visita = proximas[0] if proximas else None
        proveedor.visitas_hoy = [v for v in proximas if v.fecha == hoy]
        proveedor.tiene_visita_hoy = bool(proveedor.visitas_hoy)
    return lista


def _leer_extra(request):
    """Lee del formulario la forma de pedido, la página, el horario y las parejas de días fijos."""
    forma = request.POST.get('forma_pedido', '')
    if forma not in {valor for valor, _ in Proveedor.FORMAS_PEDIDO}:
        forma = Proveedor.VISITA
    pagina = request.POST.get('pagina_pedidos', '').strip()
    if pagina and not pagina.startswith(('http://', 'https://')):
        pagina = 'https://' + pagina
    desde = parse_time(request.POST.get('entrega_desde', '') or '') if request.POST.get('entrega_desde') else None
    hasta = parse_time(request.POST.get('entrega_hasta', '') or '') if request.POST.get('entrega_hasta') else None
    if desde and hasta and hasta < desde:
        desde, hasta = hasta, desde
    parejas = []
    for p, e in zip(request.POST.getlist('dia_pedido'), request.POST.getlist('dia_entrega')):
        if p.isdigit() and e.isdigit() and int(p) < 7 and int(e) < 7 and (int(p), int(e)) not in parejas:
            parejas.append((int(p), int(e)))
    return {
        'forma_pedido': forma,
        'pagina_pedidos': pagina if forma == Proveedor.PAGINA else '',
        'entrega_desde': desde,
        'entrega_hasta': hasta,
    }, parejas


def _guardar_parejas(proveedor, parejas):
    proveedor.dias_fijos.all().delete()
    DiaFijoProveedor.objects.bulk_create(
        [DiaFijoProveedor(proveedor=proveedor, dia_pedido=p, dia_entrega=e) for p, e in parejas]
    )


@login_required
@user_passes_test(es_admin)
def mostrar_proveedores(request):
    query = request.GET.get('q', '').strip()

    proveedores = Proveedor.objects.prefetch_related('visitas', 'dias_fijos').order_by('nombre_empresa')

    if query:
        proveedores = proveedores.filter(
            Q(nombre_empresa__icontains=query) |
            Q(nit__icontains=query) |
            Q(contacto_nombre__icontains=query)
        )

    hoy = timezone.localdate()

    activos = _preparar(proveedores.filter(activo=True), hoy)
    inactivos = _preparar(proveedores.filter(activo=False), hoy)

    # Avisos de hoy: proveedores activos que vienen hoy (agendados o por sus días fijos), sin importar la búsqueda
    todos = activos if not query else _preparar(
        Proveedor.objects.filter(activo=True).prefetch_related('visitas', 'dias_fijos'), hoy
    )
    visitas_hoy = sorted(
        (v for p in todos for v in p.visitas_hoy),
        key=lambda v: (v.proveedor.nombre_empresa, v.tipo != VisitaProveedor.PEDIDO)
    )

    datos = {
        'activos': activos,
        'inactivos': inactivos,
        'query': query,
        'hoy': hoy,
        'visitas_hoy': visitas_hoy,
    }

    return render(request, 'proveedores/lista.html', datos)


def _contexto_form(request, proveedor):
    """Datos para dibujar el formulario: los días de la semana, las horas y las parejas ya guardadas o escritas."""
    if request.method == 'POST':
        parejas = [(p, e) for p, e in zip(request.POST.getlist('dia_pedido'), request.POST.getlist('dia_entrega'))]
    elif proveedor:
        parejas = [(str(d.dia_pedido), str(d.dia_entrega)) for d in proveedor.dias_fijos.all()]
    else:
        parejas = []
    horas = []
    for h in range(5, 21):
        for m in (0, 30):
            valor = f"{h:02d}:{m:02d}"
            sufijo = 'a. m.' if h < 12 else 'p. m.'
            horas.append((valor, f"{(h - 1) % 12 + 1}:{m:02d} {sufijo}"))
    return {
        'dias_semana': DiaFijoProveedor.DIAS,
        'parejas': parejas,
        'horas': horas,
        'formas_pedido': Proveedor.FORMAS_PEDIDO,
    }


@login_required
@user_passes_test(es_admin)
def nuevo_proveedor(request):
    error_nit = False
    error_campos = False
    error_fecha = False
    datos_form = {}

    if request.method == 'POST':
        nombre_empresa = request.POST.get('nombre', '').strip()
        nit = request.POST.get('nit', '').strip()
        contacto_nombre = request.POST.get('contacto_nombre', '').strip()
        telefono = request.POST.get('telefono', '').strip()
        email = request.POST.get('correo', '').strip()
        direccion = request.POST.get('direccion', '').strip()
        fecha_visita_texto = request.POST.get('fecha_visita', '').strip()
        tipo_visita = _tipo_valido(request.POST.get('tipo_visita'))
        extra, parejas = _leer_extra(request)

        datos_form = request.POST

        if not all([nombre_empresa, nit, contacto_nombre, telefono, email]):
            error_campos = True

        elif Proveedor.objects.filter(nit=nit).exists():
            error_nit = True

        else:
            fecha_visita = None
            if fecha_visita_texto:
                fecha_visita = parse_date(fecha_visita_texto)
                if fecha_visita is None:
                    error_fecha = True

            if not error_fecha:
                proveedor = Proveedor.objects.create(
                    nombre_empresa=nombre_empresa,
                    nit=nit,
                    contacto_nombre=contacto_nombre,
                    telefono=telefono,
                    email=email,
                    direccion=direccion or None,
                    **extra,
                )
                _guardar_parejas(proveedor, parejas)

                if fecha_visita:
                    VisitaProveedor.objects.create(
                        proveedor=proveedor,
                        fecha=fecha_visita,
                        tipo=tipo_visita,
                    )

                return redirect('proveedores')

    return render(
        request,
        'proveedores/registro_y_edicion.html',
        {
            **_contexto_form(request, None),
            'error_nit': error_nit,
            'error_campos': error_campos,
            'error_fecha': error_fecha,
            'datos': datos_form,
        }
    )


@login_required
@user_passes_test(es_admin)
def editar_proveedor(request, id):
    proveedor = Proveedor.objects.filter(id=id).first()
    if proveedor is None:
        messages.info(request, 'Ese proveedor ya no existe.')
        return redirect('proveedores')

    # Un proveedor desactivado solo se puede volver a activar, no editar.
    if not proveedor.activo:
        return redirect('proveedores')

    error_nit = False
    error_campos = False
    datos_form = {}

    if request.method == 'POST':
        nombre_empresa = request.POST.get('nombre', '').strip()
        nit = request.POST.get('nit', '').strip()
        contacto_nombre = request.POST.get('contacto_nombre', '').strip()
        telefono = request.POST.get('telefono', '').strip()
        email = request.POST.get('correo', '').strip()
        direccion = request.POST.get('direccion', '').strip()
        extra, parejas = _leer_extra(request)

        datos_form = request.POST

        if not all([nombre_empresa, nit, contacto_nombre, telefono, email]):
            error_campos = True

        elif Proveedor.objects.filter(nit=nit).exclude(id=proveedor.id).exists():
            error_nit = True

        else:
            proveedor.nombre_empresa = nombre_empresa
            proveedor.nit = nit
            proveedor.contacto_nombre = contacto_nombre
            proveedor.telefono = telefono
            proveedor.email = email
            proveedor.direccion = direccion or None
            for campo, valor in extra.items():
                setattr(proveedor, campo, valor)
            proveedor.save()
            _guardar_parejas(proveedor, parejas)

            return redirect('proveedores')

    return render(
        request,
        'proveedores/registro_y_edicion.html',
        {
            **_contexto_form(request, proveedor),
            'proveedor': proveedor,
            'error_nit': error_nit,
            'error_campos': error_campos,
            'datos': datos_form,
        }
    )


@login_required
@user_passes_test(es_admin)
@require_POST
def eliminar_proveedor(request, id):
    proveedor = Proveedor.objects.filter(id=id).first()
    if proveedor is None:
        # Ya no existe (por ejemplo, se tocó dos veces «Eliminar»): se vuelve a la lista sin error
        messages.info(request, 'Ese proveedor ya no existe.')
        return redirect('proveedores')
    proveedor.delete()
    return redirect('proveedores')


@login_required
@user_passes_test(es_admin)
@require_POST
def desactivar_proveedor(request, id):
    proveedor = Proveedor.objects.filter(id=id).first()
    if proveedor is None:
        # Ya no existe (por ejemplo, se tocó dos veces «Eliminar»): se vuelve a la lista sin error
        messages.info(request, 'Ese proveedor ya no existe.')
        return redirect('proveedores')
    proveedor.activo = False
    proveedor.save(update_fields=['activo'])
    return redirect('proveedores')


@login_required
@user_passes_test(es_admin)
@require_POST
def activar_proveedor(request, id):
    proveedor = Proveedor.objects.filter(id=id).first()
    if proveedor is None:
        # Ya no existe (por ejemplo, se tocó dos veces «Eliminar»): se vuelve a la lista sin error
        messages.info(request, 'Ese proveedor ya no existe.')
        return redirect('proveedores')
    proveedor.activo = True
    proveedor.save(update_fields=['activo'])
    return redirect('proveedores')


@login_required
@user_passes_test(es_admin)
@require_POST
def agregar_visita_proveedor(request, id):
    proveedor = Proveedor.objects.filter(id=id).first()
    if proveedor is None:
        # Ya no existe (por ejemplo, se tocó dos veces «Eliminar»): se vuelve a la lista sin error
        messages.info(request, 'Ese proveedor ya no existe.')
        return redirect('proveedores')
    fecha_texto = request.POST.get('fecha', '').strip()
    fecha = parse_date(fecha_texto)
    tipo = _tipo_valido(request.POST.get('tipo_visita'))

    if fecha:
        VisitaProveedor.objects.create(
            proveedor=proveedor,
            fecha=fecha,
            tipo=tipo,
        )
    return redirect('proveedores')

#=================================================
@login_required
@user_passes_test(es_admin)
def ver_consumo(request):
    busqueda = request.GET.get('buscar', '').strip()
    fecha_inicio = request.GET.get('fecha_inicio', '')
    fecha_fin = request.GET.get('fecha_fin', '')
    mes = request.GET.get('mes', '')

    ver_todos = request.GET.get('ver_todos') == '1'

    consumos = (
        ConsumoPersonal.objects.filter(activo=True).prefetch_related('detalles__producto')
    )

    if ver_todos:
        pass

    else:

        if mes:
            anio, mes_num = mes.split('-')
            consumos = consumos.filter(fecha__year=anio, fecha__month=mes_num)

        if fecha_inicio:
                consumos = consumos.filter(fecha__gte=fecha_inicio)

        if fecha_fin:
                consumos = consumos.filter(fecha__lte=fecha_fin)

        if not mes and not fecha_inicio and not fecha_fin and not busqueda:
            hoy = timezone.localdate()
            consumos = consumos.filter(fecha=hoy)

    if busqueda:
        consumos = consumos.filter(
            Q(persona__icontains=busqueda) | Q(detalles__producto__nombre__icontains=busqueda)
        ).distinct()
    
    consumos = consumos.order_by('-fecha', '-id')

    total_general = consumos.aggregate(total=Sum('total'))['total'] or 0
    total_registros = consumos.count()
    total_productos = (
        DetalleConsumo.objects.filter(consumo__in=consumos).aggregate(total=Sum('cantidad'))['total'] or 0
    )

    resumen_personas = (
        consumos.values('persona').annotate(total_consumido=Sum('total'), cantidad_registros=Count('id'),
        )
        .order_by('-total_consumido')
    )

    return render(request, 'consumo-lista.html',{
        'consumos' : consumos,
        'busqueda' : busqueda,
        'fecha_inicio' : fecha_inicio,
        'fecha_fin' : fecha_fin,
        'mes': mes,
        'total_general' : total_general,
        'total_registros' : total_registros,
        'total_productos' : total_productos,
        'resumen_personas' : resumen_personas,
        'ver_todos': ver_todos,
    })

class _ConsumoInvalido(Exception):
    """Algo del consumo no sirve: se deshace todo (inventario incluido) y se avisa con este mensaje."""


@login_required
@user_passes_test(es_admin)
def agregar_consumo(request):
    if request.method == 'POST':
        try:
            payload = json.loads(request.body)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return JsonResponse({'ok': False, 'error': 'Datos inválidos.'}, status=400)

        persona_id = payload.get('persona_id')
        if persona_id not in ConsumoPersonal.Personas.values:
            return JsonResponse({'ok': False, 'error': 'Debes seleccionar a una persona.'}, status=400)

        hoy = timezone.localdate()
        fecha = parse_date(str(payload.get('fecha') or '')) or hoy
        if fecha > hoy:
            return JsonResponse({'ok': False, 'error': 'La fecha del consumo no puede ser futura.'}, status=400)

        # Se juntan los renglones del mismo producto (si llega dos veces, se suma la cantidad)
        cantidades = {}
        for item in payload.get('items') or []:
            try:
                producto_id = int(item.get('producto_id'))
                cantidad = int(item.get('cantidad', 0))
            except (TypeError, ValueError, AttributeError):
                continue
            if cantidad > 0:
                cantidades[producto_id] = cantidades.get(producto_id, 0) + cantidad
        if not cantidades:
            return JsonResponse({'ok': False, 'error': 'Agrega al menos un producto a la canasta.'}, status=400)

        try:
            # Todo o nada: si un producto no alcanza, no se descuenta NINGUNO y no queda el consumo.
            with transaction.atomic():
                consumo = ConsumoPersonal.objects.create(persona=persona_id, fecha=fecha, total=0, activo=True)
                productos = Producto.objects.in_bulk(cantidades.keys())
                total = 0
                for producto_id, cantidad in cantidades.items():
                    producto = productos.get(producto_id)
                    if producto is None or not producto.activo:
                        raise _ConsumoInvalido('Uno de los productos ya no está disponible. Revisa la canasta.')
                    # Igual que en las ventas: una sola instrucción que solo descuenta si alcanza,
                    # así dos personas a la vez nunca dejan el inventario en negativo.
                    filas = Producto.objects.filter(
                        pk=producto_id, activo=True, existencias__gte=cantidad
                    ).update(existencias=F('existencias') - cantidad)
                    if filas == 0:
                        producto.refresh_from_db(fields=['existencias'])
                        raise _ConsumoInvalido(
                            f'No alcanza: de {producto.nombre} solo quedan {producto.existencias}.'
                        )
                    precio = int(producto.precio_unitario)
                    subtotal = precio * cantidad
                    DetalleConsumo.objects.create(
                        consumo=consumo, producto=producto, cantidad=cantidad,
                        precio_unitario=precio, subtotal=subtotal,
                    )
                    total += subtotal
                consumo.total = total
                consumo.save(update_fields=['total'])
        except _ConsumoInvalido as e:
            return JsonResponse({'ok': False, 'error': str(e)}, status=400)
        except Exception:
            logger.exception('No se pudo guardar el consumo de %s', persona_id)
            return JsonResponse({'ok': False, 'error': 'No se pudo guardar el consumo. No se descontó nada, intenta otra vez.'}, status=500)

        messages.success(request, f'Consumo registrado para {persona_id}: ' + '$' + f'{total:,}'.replace(',', '.') + '.')
        return JsonResponse({'ok': True, 'consumo_id': consumo.id, 'redirect': reverse('ver_consumo')})

    # Solo productos que se pueden sacar: activos y con unidades
    productos = (Producto.objects.filter(activo=True, existencias__gt=0)
                 .select_related('categoria').order_by(Lower('nombre')))
    categorias = Categoria.objects.filter(productos__activo=True, productos__existencias__gt=0).distinct().order_by('nombre')

    return render(request, 'consumo-agregar.html', {
        'productos': productos,
        'categorias': categorias,
        'personas_choices': ConsumoPersonal.Personas.choices,
        'hoy': timezone.localdate(),
    })

@login_required
@user_passes_test(es_admin)
def detalle_consumo(request, pk):
    consumo = get_object_or_404(
        ConsumoPersonal.objects,
        pk=pk,
        activo=True
    )
    detalles = consumo.detalles.select_related('producto').all()

    return render(request, 'consumo-detalle.html', {
        'consumo': consumo,
        'detalles': detalles,
    })

@login_required
@user_passes_test(es_admin)
@require_POST
def eliminar_consumo(request, pk):
    with transaction.atomic():
        # select_for_update: si dos personas borran a la vez, el inventario se devuelve una sola vez
        consumo = ConsumoPersonal.objects.select_for_update().filter(pk=pk, activo=True).first()
        if consumo is None:
            messages.warning(request, 'Ese consumo ya no existe o ya se había borrado.')
            return redirect('ver_consumo')
        for detalle in consumo.detalles.all():
            Producto.objects.filter(pk=detalle.producto_id).update(existencias=F('existencias') + detalle.cantidad)
        consumo.activo = False
        consumo.save(update_fields=['activo'])

    messages.success(request, 'Consumo borrado. Las unidades volvieron al inventario.')
    return redirect('ver_consumo')

# Auto completa los productos en el formulario
@login_required
@user_passes_test(es_admin)
def buscar_productos_api(request):

    q = request.GET.get('q','').strip()
    productos_qs = Producto.objects.filter(activo=True, existencias__gt=0)

    if q:
        productos_qs = productos_qs.filter(nombre__icontains=q)

    productos = productos_qs.order_by('nombre')[:20]

    data = [{
        'id' : p.id,
        'nombre' : p.nombre,
        'precio' : float(p.precio_unitario),
        'existencias': p.existencias,
    } for p in productos ] 

    return JsonResponse({'productos': data})

@login_required
@user_passes_test(es_admin)
def buscar_sugerencias_api(request):
    q = request.GET.get('q', '').strip()
    if not q:
        return JsonResponse({'sugerencias': []})

    sugerencias = []

    for valor, texto in ConsumoPersonal.Personas.choices:
        if q.lower() in texto.lower():
            sugerencias.append({
                'tipo': 'persona',
                'valor': valor,
                'texto': f"{texto}"
            })

    productos = Producto.objects.filter(nombre__icontains=q, activo=True)[:5]
    for p in productos:
        sugerencias.append({
            'tipo': 'producto',
            'valor': p.nombre,
            'texto': f"{p.nombre}"
        })    
    return JsonResponse({'sugerencias': sugerencias})

# =========================================================
# NOTIFICACIONES (quedan guardadas en la base de datos)
# =========================================================

PERIODOS_NOTIF = {'hoy': 'Hoy', 'semana': 'Últimos 7 días', 'mes': 'Este mes', 'todo': 'Todo'}


def _volver_a(request, por_defecto='ver_notificaciones'):
    """A dónde volver después de marcar o borrar: solo direcciones de esta misma página."""
    siguiente = request.POST.get('next') or request.GET.get('next') or ''
    if siguiente and url_has_allowed_host_and_scheme(siguiente, allowed_hosts={request.get_host()},
                                                     require_https=request.is_secure()):
        return siguiente
    return reverse(por_defecto)


def _marcar_leidas(usuario, qs):
    Leida = Notificacion.leida_por.through
    ids = list(qs.exclude(leida_por=usuario).values_list('pk', flat=True))
    Leida.objects.bulk_create([Leida(notificacion_id=i, user_id=usuario.pk) for i in ids], ignore_conflicts=True)
    return len(ids)



# =========================================================
# MANUAL DE USUARIO (público: se puede consultar sin iniciar sesión)
# =========================================================

def manual_usuario(request):
    """Muestra el manual de usuario.

    Si existe el archivo static/docs/manual_usuario.pdf se ofrece además
    un botón para abrir/descargar el PDF; si no, solo se muestra la guía en pantalla.
    """
    from django.contrib.staticfiles import finders
    from django.templatetags.static import static

    pdf_url = static('docs/manual_usuario.pdf') if finders.find('docs/manual_usuario.pdf') else None
    return render(request, 'manual_usuario.html', {'pdf_url': pdf_url})


@login_required
def ver_notificaciones(request):
    usuario = request.user
    visibles = Notificacion.objects.para(usuario)

    tipo = request.GET.get('tipo', '')
    if tipo not in dict(Notificacion.TIPOS):
        tipo = ''
    periodo = request.GET.get('periodo', 'todo')
    if periodo not in PERIODOS_NOTIF:
        periodo = 'todo'
    busqueda = request.GET.get('q', '').strip()[:100]
    solo_sin_leer = request.GET.get('estado') == 'sin_leer'

    hoy = timezone.localdate()
    qs = visibles
    if periodo == 'hoy':
        qs = qs.filter(creada__date=hoy)
    elif periodo == 'semana':
        qs = qs.filter(creada__date__gte=hoy - timedelta(days=6))
    elif periodo == 'mes':
        qs = qs.filter(creada__year=hoy.year, creada__month=hoy.month)
    if busqueda:
        qs = qs.filter(Q(texto__icontains=busqueda) | Q(usuario_nombre__icontains=busqueda))

    # Cuántos hay de cada tipo (con el periodo y la búsqueda ya puestos)
    por_tipo = dict(qs.values_list('tipo').annotate(n=Count('id')).values_list('tipo', 'n'))
    tipos = [{'clave': clave, 'nombre': nombre, 'n': por_tipo.get(clave, 0)}
             for clave, nombre in Notificacion.TIPOS if por_tipo.get(clave) or clave == tipo]

    if tipo:
        qs = qs.filter(tipo=tipo)
    if solo_sin_leer:
        qs = qs.exclude(leida_por=usuario)

    pagina = Paginator(con_leida(qs, usuario), 20).get_page(request.GET.get('pagina'))

    filtros = {k: v for k, v in (('tipo', tipo), ('periodo', periodo if periodo != 'todo' else ''),
                                 ('q', busqueda), ('estado', 'sin_leer' if solo_sin_leer else '')) if v}

    stock = None
    if usuario.is_staff or usuario.is_superuser:
        bajos = Producto.objects.filter(activo=True, existencias__lte=POCAS_UNIDADES)
        stock = {
            'agotados': bajos.filter(existencias__lte=0).count(),
            'pocos': bajos.filter(existencias__gt=0).count(),
            'lista': bajos.order_by('existencias', 'nombre')[:12],
        }

    return render(request, 'notificaciones.html', {
        'pagina': pagina,
        'tipos': tipos,
        'tipo': tipo,
        'periodo': periodo,
        'periodos': PERIODOS_NOTIF,
        'busqueda': busqueda,
        'solo_sin_leer': solo_sin_leer,
        'filtros': filtros,
        'filtros_qs': urlencode(filtros),
        'hay_filtros': bool(filtros),
        'no_leidas': visibles.exclude(leida_por=usuario).count(),
        'leidas': visibles.filter(leida_por=usuario).count(),
        'total': visibles.count(),
        'stock': stock,
        'hoy': hoy.isoformat(),
    })


@login_required
def abrir_notificacion(request, id):
    """Marca el aviso como leído y lleva a la página donde pasó."""
    notif = get_object_or_404(Notificacion.objects.para(request.user), pk=id)
    notif.leida_por.add(request.user)
    destino = notif.enlace
    if destino and url_has_allowed_host_and_scheme(destino, allowed_hosts={request.get_host()},
                                                   require_https=request.is_secure()):
        return redirect(destino)
    return redirect('ver_notificaciones')


@login_required
@require_POST
def leer_notificaciones(request):
    n = _marcar_leidas(request.user, Notificacion.objects.para(request.user))
    if n:
        messages.info(request, f'Marcaste {n} aviso{"s" if n != 1 else ""} como leído{"s" if n != 1 else ""}.')
    return redirect(_volver_a(request))


@login_required
@require_POST
def borrar_notificacion(request, id):
    notif = get_object_or_404(Notificacion.objects.para(request.user), pk=id)
    notif.oculta_para.add(request.user)
    return redirect(_volver_a(request))


@login_required
@require_POST
def borrar_notificaciones_leidas(request):
    usuario = request.user
    leidas = list(Notificacion.objects.para(usuario).filter(leida_por=usuario).values_list('pk', flat=True))
    Oculta = Notificacion.oculta_para.through
    Oculta.objects.bulk_create([Oculta(notificacion_id=i, user_id=usuario.pk) for i in leidas], ignore_conflicts=True)
    if leidas:
        messages.info(request, f'Se borraron {len(leidas)} aviso{"s" if len(leidas) != 1 else ""} leído{"s" if len(leidas) != 1 else ""}.')
    return redirect(_volver_a(request))


# =========================================================
# STOCK BAJO: solo los productos agotados o con pocas unidades
# =========================================================

def _es_admin(usuario):
    return usuario.is_staff or usuario.is_superuser


@login_required
def stock_bajo(request):
    if not _es_admin(request.user):
        messages.error(request, 'No tienes permisos para ver esta página.')
        return redirect('ver_notificaciones')

    estado = request.GET.get('estado', '')
    if estado not in ('agotados', 'pocos'):
        estado = ''
    busqueda = request.GET.get('q', '').strip()[:100]

    bajos = Producto.objects.filter(activo=True, existencias__lte=POCAS_UNIDADES).select_related('categoria')
    conteo = {
        'todos': bajos.count(),
        'agotados': bajos.filter(existencias__lte=0).count(),
        'pocos': bajos.filter(existencias__gt=0).count(),
    }
    lista = bajos
    if estado == 'agotados':
        lista = lista.filter(existencias__lte=0)
    elif estado == 'pocos':
        lista = lista.filter(existencias__gt=0)
    if busqueda:
        lista = lista.filter(Q(nombre__icontains=busqueda) | Q(categoria__nombre__icontains=busqueda))

    filtros = {k: v for k, v in (('estado', estado), ('q', busqueda)) if v}
    return render(request, 'stock_bajo.html', {
        'productos': lista.order_by('existencias', 'nombre'),
        'conteo': conteo,
        'estado': estado,
        'busqueda': busqueda,
        'filtros_qs': urlencode(filtros),
        'pocas_unidades': POCAS_UNIDADES,
    })


@login_required
@require_POST
def reponer_stock(request, id):
    """Sumar unidades desde la página de stock bajo (por ejemplo, cuando llega el pedido)."""
    destino = reverse('stock_bajo')
    siguiente = request.POST.get('next', '')
    if siguiente.startswith(destino):
        destino = siguiente
    if not _es_admin(request.user):
        messages.error(request, 'No tienes permisos para cambiar el stock.')
        return redirect(destino)
    producto = get_object_or_404(Producto, pk=id, activo=True)
    texto = request.POST.get('cantidad', '').strip()
    if not texto.isdigit() or not 1 <= int(texto) <= 10000:
        messages.error(request, f'Escribe cuántas unidades de {producto.nombre} llegaron (de 1 a 10.000).')
        return redirect(destino)
    cantidad = int(texto)
    Producto.objects.filter(pk=producto.pk).update(existencias=F('existencias') + cantidad)
    producto.refresh_from_db(fields=['existencias'])
    messages.success(request, f'Se sumaron {cantidad} unidad{"es" if cantidad != 1 else ""} a {producto.nombre}: ahora hay {producto.existencias}.')
    avisar(request.user, f'Llegaron {cantidad} de {producto.nombre}: ahora hay {producto.existencias}.',
           tipo='producto', enlace=reverse('detalle_producto', args=[producto.pk]))
    return redirect(destino)