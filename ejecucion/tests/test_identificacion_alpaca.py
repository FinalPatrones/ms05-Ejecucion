"""S6-36: política por estado y HTTP de Alpaca completamente simulado."""
import json

import httpx
import respx
from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, override_settings

from ejecucion.broker.alpaca import AlpacaBrokerOrdenes, alfanumerico_ascii, ascii_imprimible
from ejecucion.infraestructura.identificacion_alpaca import (
    CAMPOS_DIRECCION,
    actualizacion_ya_aplicada,
    campos_permitidos,
    construir_actualizacion,
)

BASE = 'https://broker-api.sandbox.alpaca.markets'
TOKEN = 'https://auth.sandbox.alpaca.markets/oauth2/token'
CUENTA = 'b9b19618-22dd-4e80-8432-fc9e1ba0b27d'


class TraduccionIdentificacionTests(SimpleTestCase):
    @override_settings(ALPACA_CAMPOS_IDENTIFICACION_POR_ESTADO=None)
    def test_politica_predeterminada_y_estado_desconocido(self):
        self.assertEqual(campos_permitidos('ACTIVE'), frozenset(CAMPOS_DIRECCION))
        self.assertIn('nombre', campos_permitidos('SUBMITTED'))
        self.assertFalse(campos_permitidos('DESCONOCIDO'))

    def test_politica_configurable_y_validacion(self):
        with override_settings(ALPACA_CAMPOS_IDENTIFICACION_POR_ESTADO={'ACTIVE': ['nombre']}):
            self.assertEqual(campos_permitidos('ACTIVE'), frozenset({'nombre'}))
        with override_settings(ALPACA_CAMPOS_IDENTIFICACION_POR_ESTADO={}):
            self.assertFalse(campos_permitidos('ACTIVE'))
        for politica in ([], {'ACTIVE': 'nombre'}, {'ACTIVE': ['correo']}, {'ACTIVE': [1]}):
            with self.subTest(politica=politica):
                with override_settings(ALPACA_CAMPOS_IDENTIFICACION_POR_ESTADO=politica):
                    with self.assertRaises(ImproperlyConfigured):
                        campos_permitidos('ACTIVE')

    def test_traduce_solo_campos_modificados_y_normaliza(self):
        cuerpo = construir_actualizacion({
            'nombre': 'José', 'apellido': 'Pérez', 'direccion.linea': 'Calle Ñ',
            'direccion.departamento': 'Bogotá D.C.', 'direccion.ciudad': 'Bogotá',
            'direccion.codigoPostal': '110111', 'direccion.pais': 'COL',
            'identificacion.tipoDocumento': 'CC', 'identificacion.numeroDocumento': '123',
            'identificacion.fechaNacimiento': '1990-01-01',
            'identificacion.paisCiudadania': 'COL', 'identificacion.paisNacimiento': 'COL',
            'identificacion.paisResidenciaFiscal': 'COL',
        }, ascii_imprimible, alfanumerico_ascii)
        self.assertEqual(cuerpo['identity'], {
            'given_name': 'Jose', 'family_name': 'Perez', 'tax_id_type': 'NOT_SPECIFIED',
            'tax_id': '123', 'date_of_birth': '1990-01-01', 'country_of_citizenship': 'COL',
            'country_of_birth': 'COL', 'country_of_tax_residence': 'COL'})
        self.assertEqual(cuerpo['contact'], {
            'street_address': ['Calle N'], 'state': 'Bogota D C', 'city': 'Bogota',
            'postal_code': '110111', 'country': 'COL'})
        self.assertEqual(construir_actualizacion({'nombre': 'Ana'}, ascii_imprimible,
                                                alfanumerico_ascii), {'identity': {'given_name': 'Ana'}})

    def test_campo_vacio_y_reconciliacion(self):
        with self.assertRaises(ValueError):
            construir_actualizacion({'nombre': '   '}, ascii_imprimible, alfanumerico_ascii)
        cuerpo = {'contact': {'city': 'Bogota'}}
        self.assertTrue(actualizacion_ya_aplicada({'contact': {'city': 'Bogota', 'country': 'COL'}}, cuerpo))
        self.assertFalse(actualizacion_ya_aplicada({'contact': {'city': 'Cali'}}, cuerpo))
        self.assertFalse(actualizacion_ya_aplicada({'contact': None}, cuerpo))


@override_settings(ALPACA_CAMPOS_IDENTIFICACION_POR_ESTADO=None)
class AlpacaIdentificacionTests(SimpleTestCase):
    def setUp(self):
        self.http = respx.mock(assert_all_mocked=True, assert_all_called=False)
        self.http.start()
        self.addCleanup(self.http.stop)
        self.token = self.http.post(TOKEN).respond(200, json={'access_token': 't', 'expires_in': 3600})
        self.broker = AlpacaBrokerOrdenes(BASE, TOKEN, 'id', 'secreto')
        self.url = f'{BASE}/v1/accounts/{CUENTA}'
        self.consulta = self.http.get(self.url).respond(200, json={'status': 'ACTIVE'})
        self.actualizacion = self.http.patch(self.url).respond(200, json={})

    def test_patch_exitoso_envia_solo_lo_modificado(self):
        resultado = self.broker.actualizar_identificacion(CUENTA, {'direccion.ciudad': 'Bogotá'})
        self.assertEqual((resultado.tipo, resultado.estado_externo), ('OK', 'ACTIVE'))
        self.assertEqual(json.loads(self.actualizacion.calls.last.request.content), {'contact': {'city': 'Bogota'}})
        self.assertEqual(self.actualizacion.call_count, 1)

    def test_409_es_controlado_y_no_expone_el_cuerpo(self):
        self.actualizacion.respond(409, json={'message': 'Dato personal confidencial'})
        resultado = self.broker.actualizar_identificacion(CUENTA, {'direccion.ciudad': 'Bogotá'})
        self.assertEqual(resultado.tipo, 'RECHAZADO')
        self.assertIn('estado actual', resultado.motivo)
        self.assertNotIn('confidencial', resultado.motivo)
        self.assertEqual(self.actualizacion.call_count, 1)

    def test_otros_4xx_no_renuevan_token_ni_repiten_patch(self):
        for codigo in (400, 401, 403, 422):
            self.actualizacion.respond(codigo)
            with self.subTest(codigo=codigo):
                self.assertEqual(self.broker.actualizar_identificacion(
                    CUENTA, {'direccion.ciudad': 'Bogotá'}).tipo, 'RECHAZADO')
        self.assertEqual(self.actualizacion.call_count, 4)
        self.assertEqual(self.token.call_count, 1)

    def test_429_5xx_y_timeout_de_patch_reintentan(self):
        for respuesta in (httpx.Response(429, headers={'Retry-After': '45'}),
                          httpx.Response(503), httpx.ReadTimeout('Temporal')):
            self.actualizacion.mock(side_effect=[respuesta])
            with self.subTest(respuesta=respuesta):
                resultado = self.broker.actualizar_identificacion(CUENTA, {'direccion.ciudad': 'Bogotá'})
                self.assertEqual(resultado.tipo, 'REINTENTAR')
                if isinstance(respuesta, httpx.Response) and respuesta.status_code == 429:
                    self.assertEqual(resultado.esperar_segundos, 45)

    def test_identidad_bloqueada_no_hace_patch(self):
        self.assertEqual(self.broker.actualizar_identificacion(CUENTA, {'nombre': 'Ana'}).tipo, 'RECHAZADO')
        self.assertFalse(self.actualizacion.called)

    def test_valores_ya_aplicados_no_repiten_patch(self):
        self.consulta.respond(200, json={'status': 'ACTIVE', 'contact': {'city': 'Bogota'}})
        self.assertEqual(self.broker.actualizar_identificacion(
            CUENTA, {'direccion.ciudad': 'Bogotá'}).tipo, 'OK')
        self.assertFalse(self.actualizacion.called)

    def test_datos_no_traducibles_y_estado_invalido_se_rechazan(self):
        self.assertEqual(self.broker.actualizar_identificacion(
            CUENTA, {'direccion.ciudad': '   '}).tipo, 'RECHAZADO')
        for datos in ([], {}, {'status': None}):
            self.consulta.respond(200, json=datos)
            with self.subTest(datos=datos):
                self.assertEqual(self.broker.actualizar_identificacion(
                    CUENTA, {'direccion.ciudad': 'Bogotá'}).tipo, 'RECHAZADO')
        self.consulta.respond(200, text='JSON inválido')
        self.assertEqual(self.broker.actualizar_identificacion(
            CUENTA, {'direccion.ciudad': 'Bogotá'}).tipo, 'RECHAZADO')
        self.assertFalse(self.actualizacion.called)

    def test_error_consultando_cuenta_no_hace_patch(self):
        self.consulta.respond(503)
        self.assertEqual(self.broker.actualizar_identificacion(
            CUENTA, {'direccion.ciudad': 'Bogotá'}).tipo, 'REINTENTAR')
        self.assertFalse(self.actualizacion.called)

    def test_error_del_token_se_traduce_sin_hacer_patch(self):
        for codigo, esperado in ((401, 'RECHAZADO'), (429, 'REINTENTAR'), (503, 'REINTENTAR')):
            self.token.respond(codigo)
            with self.subTest(codigo=codigo):
                self.assertEqual(self.broker.actualizar_identificacion(
                    CUENTA, {'direccion.ciudad': 'Bogotá'}).tipo, esperado)
        self.token.respond(200, json={})
        self.assertEqual(self.broker.actualizar_identificacion(
            CUENTA, {'direccion.ciudad': 'Bogotá'}).tipo, 'RECHAZADO')
        self.assertFalse(self.actualizacion.called)
