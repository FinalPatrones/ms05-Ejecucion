import uuid

from django.test import TestCase, override_settings

from ejecucion.models import CuentaBroker

TOKEN = 'token-de-prueba'
INTERNO = {'HTTP_X_INTERNAL_TOKEN': TOKEN}


@override_settings(INTERNAL_TOKEN=TOKEN)
class EstadoCuentaTests(TestCase):
    def test_sin_token_interno_es_401(self):
        usuario = uuid.uuid4()
        CuentaBroker.objects.create(usuario_id=usuario)
        self.assertEqual(self.client.get(f'/interno/cuentas/{usuario}').status_code, 401)
        r = self.client.get(f'/interno/cuentas/{usuario}', HTTP_X_INTERNAL_TOKEN='otro')
        self.assertEqual(r.status_code, 401)

    def test_pendiente(self):
        usuario = uuid.uuid4()
        CuentaBroker.objects.create(usuario_id=usuario, intentos=2, ultimo_error='el broker respondió 503')

        r = self.client.get(f'/interno/cuentas/{usuario}', **INTERNO)

        self.assertEqual(r.status_code, 200)
        cuerpo = r.json()
        self.assertEqual(cuerpo['usuarioId'], str(usuario))
        self.assertEqual(cuerpo['estado'], 'PENDIENTE')
        self.assertEqual(cuerpo['intentos'], 2)
        self.assertIsNone(cuerpo['motivo'])
        self.assertIsNone(cuerpo['alpacaAccountId'])

    def test_rechazada_muestra_el_motivo(self):  # CA3
        usuario = uuid.uuid4()
        CuentaBroker.objects.create(
            usuario_id=usuario, estado=CuentaBroker.Estado.RECHAZADA, ultimo_error='identity.tax_id no es válido')

        cuerpo = self.client.get(f'/interno/cuentas/{usuario}', **INTERNO).json()

        self.assertEqual(cuerpo['estado'], 'RECHAZADA')
        self.assertEqual(cuerpo['motivo'], 'identity.tax_id no es válido')

    def test_activa(self):
        usuario, alpaca = uuid.uuid4(), uuid.uuid4()
        CuentaBroker.objects.create(
            usuario_id=usuario, alpaca_account_id=alpaca, estado=CuentaBroker.Estado.ACTIVA, estado_alpaca='ACTIVE')

        cuerpo = self.client.get(f'/interno/cuentas/{usuario}', **INTERNO).json()

        self.assertEqual(cuerpo['estado'], 'ACTIVA')
        self.assertEqual(cuerpo['estadoBroker'], 'ACTIVE')
        self.assertEqual(cuerpo['alpacaAccountId'], str(alpaca))

    def test_no_expone_datos_sensibles(self):
        usuario = uuid.uuid4()
        CuentaBroker.objects.create(usuario_id=usuario, datos_registro={'documento': {'numero': '123-45-6789'}})

        r = self.client.get(f'/interno/cuentas/{usuario}', **INTERNO)

        self.assertNotIn('123-45-6789', r.content.decode())

    def test_no_existe(self):
        r = self.client.get(f'/interno/cuentas/{uuid.uuid4()}', **INTERNO)
        self.assertEqual(r.status_code, 404)

    def test_solo_get(self):
        r = self.client.post(f'/interno/cuentas/{uuid.uuid4()}')
        self.assertEqual(r.status_code, 405)
