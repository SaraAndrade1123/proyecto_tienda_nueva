from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from productos.models import Producto
from .models import Notificacion

User = get_user_model()


class StockBajoTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser('jefe', 'j@a.co', 'clave-segura-123')
        cls.normal = User.objects.create_user('normal', 'n@a.co', 'clave-segura-123')
        crear = lambda nombre, n, activo=True: Producto.objects.create(
            nombre=nombre, precio_unitario=1000, cantidad=1, existencias=n, activo=activo)
        cls.agotado = crear('Arroz', 0)
        cls.poco = crear('Leche', 3)
        cls.bien = crear('Pan', 40)
        cls.suspendido = crear('Viejo', 0, activo=False)

    def setUp(self):
        self.client.force_login(self.admin)

    def nombres(self, **filtros):
        r = self.client.get(reverse('stock_bajo'), filtros)
        return [p.nombre for p in r.context['productos']]

    def test_solo_salen_los_que_hay_que_revisar(self):
        self.assertEqual(self.nombres(), ['Arroz', 'Leche'])
        self.assertEqual(self.nombres(estado='agotados'), ['Arroz'])
        self.assertEqual(self.nombres(estado='pocos'), ['Leche'])
        self.assertEqual(self.nombres(q='lech'), ['Leche'])

    def test_las_notificaciones_llevan_a_esta_pagina(self):
        r = self.client.get(reverse('ver_notificaciones'))
        self.assertContains(r, reverse('stock_bajo'))

    def test_reponer_suma_y_deja_aviso(self):
        r = self.client.post(reverse('reponer_stock', args=[self.agotado.id]), {'cantidad': '12'})
        self.assertRedirects(r, reverse('stock_bajo'), fetch_redirect_response=False)
        self.agotado.refresh_from_db()
        self.assertEqual(self.agotado.existencias, 12)
        self.assertTrue(Notificacion.objects.filter(texto__contains='Llegaron 12 de Arroz').exists())
        self.assertEqual(self.nombres(), ['Leche'])

    def test_reponer_valida_la_cantidad(self):
        for malo in ('', '0', '-3', 'abc', '99999'):
            self.client.post(reverse('reponer_stock', args=[self.poco.id]), {'cantidad': malo})
        self.poco.refresh_from_db()
        self.assertEqual(self.poco.existencias, 3)

    def test_empleado_no_entra(self):
        self.client.force_login(self.normal)
        self.assertRedirects(self.client.get(reverse('stock_bajo')), reverse('ver_notificaciones'))
        self.client.post(reverse('reponer_stock', args=[self.poco.id]), {'cantidad': '5'})
        self.poco.refresh_from_db()
        self.assertEqual(self.poco.existencias, 3)