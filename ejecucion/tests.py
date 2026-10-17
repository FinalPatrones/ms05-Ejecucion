from django.test import TestCase


class SaludTests(TestCase):
    def test_salud_responde_ok(self):
        respuesta = self.client.get('/salud')
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta.json(), {'servicio': 'ms05', 'estado': 'ok'})
