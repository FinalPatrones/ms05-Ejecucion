"""Lectura de instantáneas exactas sin conexiones a ms01."""
import uuid

import httpx
import respx
from django.test import SimpleTestCase, override_settings

from ejecucion.identidad.ms01 import (
    IdentificacionRechazada,
    IdentificacionTemporal,
    obtener_version_identificacion,
)


@override_settings(MS01_URL='http://ms01:8080', MS01_TIMEOUT_SEGUNDOS=3)
class VersionIdentificacionTests(SimpleTestCase):
    def setUp(self):
        self.usuario = uuid.uuid4()
        self.url = f'http://ms01:8080/interno/usuarios/{self.usuario}/identificacion/versiones/2'
        self.datos = {'usuarioId': str(self.usuario), 'versionDatos': 2,
                      'campos': {'direccion.ciudad': 'Bogotá'}}

    @respx.mock
    def test_consulta_version_exacta_con_timeout(self):
        ruta = respx.get(self.url).respond(200, json=self.datos)
        valores = obtener_version_identificacion(self.usuario, 2, ['direccion.ciudad'])
        self.assertEqual(valores, self.datos['campos'])
        self.assertEqual(ruta.call_count, 1)
        self.assertEqual(ruta.calls.last.request.extensions['timeout']['read'], 3)

    @respx.mock
    def test_429_5xx_y_timeout_son_temporales(self):
        ruta = respx.get(self.url)
        for respuesta in (httpx.Response(429), httpx.Response(503), httpx.ReadTimeout('Temporal')):
            ruta.mock(side_effect=[respuesta])
            with self.subTest(respuesta=respuesta), self.assertRaises(IdentificacionTemporal):
                obtener_version_identificacion(self.usuario, 2, ['direccion.ciudad'])

    @respx.mock
    def test_4xx_es_rechazo_permanente(self):
        ruta = respx.get(self.url)
        for codigo in (400, 401, 404, 409):
            ruta.respond(codigo)
            with self.subTest(codigo=codigo), self.assertRaises(IdentificacionRechazada):
                obtener_version_identificacion(self.usuario, 2, ['direccion.ciudad'])

    @respx.mock
    def test_rechaza_instantaneas_inconsistentes_sin_exponer_valores(self):
        ruta = respx.get(self.url)
        casos = [None, [], {**self.datos, 'usuarioId': str(uuid.uuid4())},
                 {**self.datos, 'versionDatos': True}, {**self.datos, 'versionDatos': 1},
                 {**self.datos, 'campos': {}}, {**self.datos, 'campos': []},
                 {**self.datos, 'campos': {'direccion.ciudad': ' '}},
                 {**self.datos, 'campos': {'direccion.ciudad': 123}},
                 {**self.datos, 'campos': {'direccion.ciudad': 'Bogotá', 'nombre': 'Ana'}}]
        for datos in casos:
            ruta.respond(200, json=datos)
            with self.subTest(datos=datos), self.assertRaises(IdentificacionRechazada) as error:
                obtener_version_identificacion(self.usuario, 2, ['direccion.ciudad'])
            self.assertNotIn('Bogotá', str(error.exception))
        ruta.respond(200, text='JSON inválido')
        with self.assertRaises(IdentificacionRechazada):
            obtener_version_identificacion(self.usuario, 2, ['direccion.ciudad'])
