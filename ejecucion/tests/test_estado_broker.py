import uuid
from unittest import mock

import respx
from django.test import TestCase, override_settings

from ejecucion.broker.alpaca import AlpacaBrokerOrdenes, sondear
from ejecucion.models import CuentaBroker

ADMIN = {'HTTP_X_USUARIO_ROLES': 'ADMINISTRADOR'}


class EstadoBrokerTests(TestCase):
    def test_solo_administrador(self):
        self.assertEqual(self.client.get('/admin/broker/estado', HTTP_X_USUARIO_ROLES='INVERSIONISTA').status_code,
                         403)

    @override_settings(BROKER_CUENTAS_BACKEND='falso')
    def test_resume_sin_exponer_credenciales(self):
        CuentaBroker.objects.create(usuario_id=uuid.uuid4(), estado=CuentaBroker.Estado.ACTIVA)
        r = self.client.get('/admin/broker/estado', **ADMIN)
        cuerpo = r.json()
        self.assertEqual(r.status_code, 200)
        self.assertTrue(cuerpo['conectado'])
        self.assertEqual(cuerpo['cuentas'], {'ACTIVA': 1})
        self.assertNotIn('secret', r.content.decode().lower())

    @override_settings(BROKER_CUENTAS_BACKEND='alpaca', ALPACA_CLIENT_ID='', ALPACA_CLIENT_SECRET='')
    def test_sin_credenciales(self):
        cuerpo = self.client.get('/admin/broker/estado', **ADMIN).json()
        self.assertEqual((cuerpo['credencialesConfiguradas'], cuerpo['conectado']), (False, False))

    @override_settings(BROKER_CUENTAS_BACKEND='alpaca', ALPACA_CLIENT_ID='id', ALPACA_CLIENT_SECRET='s')
    def test_con_credenciales_sondea(self):
        with mock.patch('ejecucion.broker.alpaca.sondear', return_value=(True, 120, 'ok')):
            cuerpo = self.client.get('/admin/broker/estado', **ADMIN).json()
        self.assertEqual((cuerpo['conectado'], cuerpo['latenciaMs']), (True, 120))

    @respx.mock
    def test_sondeo_real_contra_la_api_simulada(self):
        base, token = 'https://broker.test', 'https://auth.test/token'
        respx.post(token).respond(200, json={'access_token': 't', 'expires_in': 3600})
        respx.get(f'{base}/v1/accounts').respond(200, json=[])
        self.assertTrue(sondear(AlpacaBrokerOrdenes(base, token, 'id', 's'))[0])
        respx.get(f'{base}/v1/accounts').respond(500)
        self.assertFalse(sondear(AlpacaBrokerOrdenes(base, token, 'id', 's'))[0])
        respx.post('https://auth2.test/token').respond(401)
        self.assertIn('autenticación', sondear(AlpacaBrokerOrdenes(base, 'https://auth2.test/token', 'id', 's'))[2])
