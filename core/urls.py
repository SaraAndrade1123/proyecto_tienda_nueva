
from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static
from django.shortcuts import redirect


def inicio(request):
    return redirect('informacion_tienda')


urlpatterns = [
    path('admin/', admin.site.urls),
    path('usuarios/', include('accounts.urls')),
    path('inventario/', include('gestor_inventario.urls')),
    path('productos/', include('productos.urls')),
    path('reportes/', include('reportes.urls')),
    path('salidas/', include('salidas.urls')),
    path('caja/', include('caja.urls')),
    path('', inicio, name='inicio'),
]


if settings.DEBUG:
    urlpatterns += static(
        settings.MEDIA_URL,
        document_root=settings.MEDIA_ROOT
    )
