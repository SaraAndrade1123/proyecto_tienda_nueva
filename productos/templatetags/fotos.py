from django import template

register = template.Library()

MARCA = '/image/upload/'


@register.filter
def foto(imagen, ancho=600):
    """Dirección de la foto ya achicada por Cloudinary (formato liviano y máximo `ancho` píxeles).

    Uso en una plantilla:   <img src="{{ producto.imagen|foto:640 }}">
    Si la foto no está en Cloudinary (por ejemplo, en pruebas) devuelve la dirección normal."""
    if not imagen:
        return ''
    try:
        url = imagen.url
    except ValueError:
        return ''
    if MARCA in url:
        url = url.replace(MARCA, f'{MARCA}f_auto,q_auto,c_limit,w_{int(ancho)}/', 1)
    return url