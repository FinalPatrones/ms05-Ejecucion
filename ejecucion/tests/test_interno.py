import uuid

from django.test import Client, TestCase, override_settings

TOKEN = 'token-de-prueba'


@override_settings(INTERNAL_TOKEN=TOKEN)
class CsrfServicioInternoTests(TestCase):
    """El CSRF sigue activo; solo /interno/* con el token interno válido se libera."""

    def setUp(self):
        self.cliente = Client(enforce_csrf_checks=True)
        self.url = f'/interno/ordenes/{uuid.uuid4()}/cancelar'

    def test_con_token_valido_pasa_sin_cookie_csrf(self):
        r = self.cliente.post(self.url, HTTP_X_INTERNAL_TOKEN=TOKEN)
        self.assertEqual(r.status_code, 404)  # llegó a la vista: la orden no existe

    def test_sin_token_o_con_otro_lo_frena_el_csrf(self):
        self.assertEqual(self.cliente.post(self.url).status_code, 403)
        self.assertEqual(self.cliente.post(self.url, HTTP_X_INTERNAL_TOKEN='otro').status_code, 403)

    def test_fuera_de_interno_el_token_no_libera_el_csrf(self):
        r = self.cliente.post('/admin/broker/estado', HTTP_X_INTERNAL_TOKEN=TOKEN)
        self.assertEqual(r.status_code, 403)

    @override_settings(INTERNAL_TOKEN='')
    def test_sin_token_configurado_nadie_se_libera(self):
        self.assertEqual(self.cliente.post(self.url, HTTP_X_INTERNAL_TOKEN='').status_code, 403)
