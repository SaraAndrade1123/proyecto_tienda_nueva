from django import template

register = template.Library()

# Cada categoría tiene su propio color. El color sale del id: se gira el tono 137,5 grados
# por cada número (el "ángulo de oro"), así dos categorías seguidas nunca quedan parecidas
# y no se acaban los colores aunque haya muchas categorías.
# Uso: style="--h: {{ producto.categoria_id|tono }}"  (da un número de 0 a 359)
GIRO = 137.508


@register.filter
def tono(valor):
    try:
        return int(int(valor) * GIRO % 360)
    except (TypeError, ValueError):
        return 0