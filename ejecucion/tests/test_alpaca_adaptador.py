import json
import logging

import httpx
import respx
from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase

from ejecucion.broker.alpaca import AlpacaBrokerCuentas, mapear_a_alpaca

from .datos import DOCUMENTO, FECHA_NACIMIENTO, datos_usuario

BASE = 'https://broker-api.sandbox.alpaca.markets'
TOKEN_URL = 'https://auth.sandbox.alpaca.markets/oauth2/token'
TOKEN = 'token-secreto-xyz'
ID_CUENTA = 'b9b19618-22dd-4e80-8432-fc9e1ba0b27d'


def _adaptador():
    return AlpacaBrokerCuentas(BASE, TOKEN_URL, 'id-cliente', 'secreto-cliente')


class AlpacaBrokerCuentasTests(SimpleTestCase):
    def setUp(self):
        # Todo HTTP no simulado falla: ninguna prueba llega a Alpaca de verdad.
        self.http = respx.mock(assert_all_mocked=True, assert_all_called=False)
        self.http.start()
        self.addCleanup(self.http.stop)
        self.ruta_token = self.http.post(TOKEN_URL).respond(200, json={'access_token': TOKEN, 'expires_in': 3600})

    def test_crea_la_cuenta_y_lee_el_estado_devuelto(self):
        ruta = self.http.post(f'{BASE}/v1/accounts').respond(201, json={'id': ID_CUENTA, 'status': 'SUBMITTED'})

        r = _adaptador().crear_cuenta(datos_usuario())

        self.assertEqual((r.tipo, r.account_id, r.estado_broker), ('OK', ID_CUENTA, 'SUBMITTED'))
        peticion = ruta.calls.last.request
        self.assertEqual(peticion.headers['Authorization'], f'Bearer {TOKEN}')
        cuerpo = json.loads(peticion.content)
        self.assertEqual(cuerpo['identity']['tax_id'], DOCUMENTO)
        self.assertEqual(cuerpo['contact']['email_address'], 'ana.perez@example.com')
        self.assertEqual(cuerpo['agreements'][0]['agreement'], 'customer_agreement')
        token_req = self.ruta_token.calls.last.request.content.decode()
        self.assertIn('grant_type=client_credentials', token_req)

    def test_reutiliza_el_token_mientras_no_venza(self):
        self.http.post(f'{BASE}/v1/accounts').respond(201, json={'id': ID_CUENTA, 'status': 'SUBMITTED'})
        adaptador = _adaptador()

        adaptador.crear_cuenta(datos_usuario())
        adaptador.crear_cuenta(datos_usuario())

        self.assertEqual(self.ruta_token.call_count, 1)

    def test_renueva_el_token_si_esta_por_vencer(self):
        self.ruta_token.respond(200, json={'access_token': TOKEN, 'expires_in': 30})  # menos que el margen
        self.http.post(f'{BASE}/v1/accounts').respond(201, json={'id': ID_CUENTA, 'status': 'SUBMITTED'})
        adaptador = _adaptador()

        adaptador.crear_cuenta(datos_usuario())
        adaptador.crear_cuenta(datos_usuario())

        self.assertEqual(self.ruta_token.call_count, 2)

    def test_401_renueva_el_token_una_vez(self):
        self.http.post(f'{BASE}/v1/accounts').mock(side_effect=[
            httpx.Response(401), httpx.Response(201, json={'id': ID_CUENTA, 'status': 'ACTIVE'})])

        r = _adaptador().crear_cuenta(datos_usuario())

        self.assertEqual(r.tipo, 'OK')
        self.assertEqual(self.ruta_token.call_count, 2)

    def test_5xx_reintenta(self):
        self.http.post(f'{BASE}/v1/accounts').respond(503)
        r = _adaptador().crear_cuenta(datos_usuario())
        self.assertEqual(r.tipo, 'REINTENTAR')
        self.assertIsNone(r.esperar_segundos)

    def test_timeout_reintenta(self):
        self.http.post(f'{BASE}/v1/accounts').mock(side_effect=httpx.ReadTimeout('lento'))
        r = _adaptador().crear_cuenta(datos_usuario())
        self.assertEqual(r.tipo, 'REINTENTAR')
        self.assertIn('timeout', r.motivo)

    def test_429_usa_retry_after(self):
        self.http.post(f'{BASE}/v1/accounts').respond(429, headers={'Retry-After': '17'})
        r = _adaptador().crear_cuenta(datos_usuario())
        self.assertEqual((r.tipo, r.esperar_segundos), ('REINTENTAR', 17))

    def test_422_rechaza_con_el_motivo_de_alpaca(self):
        self.http.post(f'{BASE}/v1/accounts').respond(
            422, json={'code': 40010001, 'message': 'identity.date_of_birth is invalid'})
        r = _adaptador().crear_cuenta(datos_usuario())
        self.assertEqual((r.tipo, r.motivo), ('RECHAZADO', 'identity.date_of_birth is invalid'))

    def test_falla_el_servidor_de_tokens_reintenta_sin_rechazar_al_usuario(self):
        self.ruta_token.respond(500)
        cuentas = self.http.post(f'{BASE}/v1/accounts')
        r = _adaptador().crear_cuenta(datos_usuario())
        self.assertEqual(r.tipo, 'REINTENTAR')
        self.assertFalse(cuentas.called)

    def test_409_adopta_la_cuenta_existente(self):
        self.http.post(f'{BASE}/v1/accounts').respond(409, json={'message': 'email address already exists'})
        busqueda = self.http.get(f'{BASE}/v1/accounts').respond(200, json=[
            {'id': ID_CUENTA, 'status': 'ACTIVE', 'contact': {'email_address': 'Ana.Perez@example.com'}}])

        r = _adaptador().crear_cuenta(datos_usuario())

        self.assertEqual((r.tipo, r.account_id, r.estado_broker), ('OK', ID_CUENTA, 'ACTIVE'))
        self.assertEqual(busqueda.calls.last.request.url.params['query'], 'ana.perez@example.com')

    def test_409_sin_cuenta_encontrada_rechaza(self):
        self.http.post(f'{BASE}/v1/accounts').respond(409, json={'message': 'email address already exists'})
        self.http.get(f'{BASE}/v1/accounts').respond(200, json=[])
        r = _adaptador().crear_cuenta(datos_usuario())
        self.assertEqual((r.tipo, r.motivo), ('RECHAZADO', 'email address already exists'))

    def test_datos_incompletos_se_rechazan_sin_llamar_a_alpaca(self):
        cuentas = self.http.post(f'{BASE}/v1/accounts')
        datos = datos_usuario()
        del datos['fechaNacimiento']

        r = _adaptador().crear_cuenta(datos)

        self.assertEqual(r.tipo, 'RECHAZADO')
        self.assertIn('fechaNacimiento', r.motivo)
        self.assertFalse(cuentas.called)

    def test_los_logs_no_contienen_datos_sensibles(self):
        self.http.post(f'{BASE}/v1/accounts').mock(side_effect=[
            httpx.Response(401), httpx.Response(503)])
        with self.assertLogs(level=logging.DEBUG) as logs:
            adaptador = _adaptador()
            adaptador.crear_cuenta(datos_usuario())
            self.http.post(f'{BASE}/v1/accounts').respond(201, json={'id': ID_CUENTA, 'status': 'SUBMITTED'})
            adaptador.crear_cuenta(datos_usuario())
        texto = '\n'.join(logs.output)
        for sensible in (DOCUMENTO, FECHA_NACIMIENTO, TOKEN, 'secreto-cliente'):
            self.assertNotIn(sensible, texto)


class ConfiguracionTests(SimpleTestCase):
    def test_exige_credenciales(self):
        with self.assertRaises(ImproperlyConfigured):
            AlpacaBrokerCuentas(BASE, '', 'id', 'secreto')


class MapeoTests(SimpleTestCase):
    def test_paises_por_defecto_y_divulgaciones_en_falso(self):
        cuerpo = mapear_a_alpaca(datos_usuario())
        self.assertEqual(cuerpo['identity']['country_of_birth'], 'USA')
        self.assertEqual(cuerpo['identity']['country_of_tax_residence'], 'USA')
        self.assertFalse(any(cuerpo['disclosures'].values()))
        self.assertEqual(cuerpo['contact']['state'], 'CA')


class AsciiAlpacaTests(SimpleTestCase):
    def test_quita_tildes_y_letras_especiales(self):
        from ejecucion.broker.alpaca import ascii_imprimible

        self.assertEqual(ascii_imprimible('Bogotá D.C.'), 'Bogota D.C.')
        self.assertEqual(ascii_imprimible('Ñuñoa  Peñalosa'), 'Nunoa Penalosa')
        self.assertEqual(ascii_imprimible('Müller Straße Ærø'), 'Muller Strasse AEro')
        self.assertEqual(ascii_imprimible('Calle 1\t#2-3\x00'), 'Calle 1 #2-3')
        self.assertEqual(ascii_imprimible('東京'), '')
        self.assertIsNone(ascii_imprimible(None))

    def test_el_cuerpo_de_alpaca_va_en_ascii(self):
        datos = datos_usuario(nombres='José Ángel', apellidos='Peña Núñez')
        datos['direccion'] = {**datos['direccion'], 'ciudad': 'Bogotá', 'estado': 'Cundinamarca',
                              'lineas': ['Calle 40 # 8-50, Teusaquillo']}
        cuerpo = mapear_a_alpaca(datos)
        self.assertEqual(cuerpo['contact']['city'], 'Bogota')
        self.assertEqual(cuerpo['identity']['given_name'], 'Jose Angel')
        self.assertEqual(cuerpo['identity']['family_name'], 'Pena Nunez')
        self.assertTrue(all(32 <= ord(ch) < 127 for ch in json.dumps(cuerpo, ensure_ascii=False)))
