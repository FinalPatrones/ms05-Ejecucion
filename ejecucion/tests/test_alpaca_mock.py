"""Pruebas HTTP del mock QA; no validan la tolerancia a fallos de ms05."""

import json
import socket
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection, RemoteDisconnected
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlencode

from pruebas.alpaca_mock.servidor import ServidorMock


class AlpacaMockTests(unittest.TestCase):
    def setUp(self):
        self.temporal = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporal.cleanup)
        self.registro = Path(self.temporal.name) / 'llamadas.jsonl'
        self.servidor = ServidorMock(('127.0.0.1', 0), self.registro)
        # server_close espera las escrituras de evidencias antes de eliminar el temporal.
        self.servidor.daemon_threads = False
        self.hilo = threading.Thread(target=self.servidor.serve_forever, kwargs={'poll_interval': 0.01})
        self.hilo.start()
        self.addCleanup(self._cerrar)
        _, self.cuenta, _ = self.peticion('POST', '/v1/accounts', {'contact': {'email_address': 'qa@example.com'}})
        self.ruta = f"/v1/trading/accounts/{self.cuenta['id']}/orders"
        self.orden = {'client_order_id': 'c3a1e7d2-2222-4f0b-8c1a-7e6d5c4b3a29', 'symbol': 'AAPL',
                      'qty': '10', 'side': 'buy', 'type': 'limit', 'time_in_force': 'day', 'limit_price': '228.5'}

    def _cerrar(self):
        self.servidor.shutdown()
        self.servidor.server_close()
        self.hilo.join(timeout=2)

    def peticion(self, metodo, ruta, datos=None, timeout=5):
        conexion = HTTPConnection(*self.servidor.server_address, timeout=timeout)
        try:
            conexion.request(metodo, ruta, body=json.dumps(datos) if datos is not None else None,
                             headers={'Content-Type': 'application/json',
                                      'Authorization': 'Bearer secreto-no-registrar'})
            respuesta = conexion.getresponse()
            cuerpo = respuesta.read()
            return respuesta.status, json.loads(cuerpo) if cuerpo else None, dict(respuesta.getheaders())
        finally:
            conexion.close()

    def configurar(self, modo, operacion='crear_orden', **opciones):
        codigo, _, _ = self.peticion('POST', '/__control/configuracion',
                                     {'operacion': operacion, 'modo': modo, **opciones})
        self.assertEqual(codigo, 200)

    def crear(self, **cambios):
        return self.peticion('POST', self.ruta, {**self.orden, **cambios})

    def almacenadas(self):
        return self.peticion('GET', '/__control/ordenes')[1]

    def esperar(self, condicion):
        limite = time.monotonic() + 2
        while time.monotonic() < limite:
            if condicion():
                return
            time.sleep(0.005)
        self.fail('La condición no se cumplió dentro de 2 segundos')

    def test_creacion_normal_sin_ejecucion_automatica(self):
        codigo, orden, _ = self.crear()
        self.assertEqual(codigo, 200)
        self.assertEqual((orden['status'], orden['filled_qty'], orden['filled_avg_price']), ('accepted', '0', None))
        self.assertEqual(self.peticion('GET', f"{self.ruta}/{orden['id']}")[1], orden)

    def test_consulta_por_client_order_id(self):
        _, orden, _ = self.crear()
        consulta = urlencode({'client_order_id': self.orden['client_order_id']})
        codigo, encontrada, _ = self.peticion('GET', f'{self.ruta}:by_client_order_id?{consulta}')
        self.assertEqual((codigo, encontrada['id']), (200, orden['id']))

    def test_duplicados_concurrentes_y_aislamiento_por_cuenta(self):
        with ThreadPoolExecutor(max_workers=6) as ejecutor:
            respuestas = list(ejecutor.map(lambda _: self.crear(), range(6)))
        self.assertEqual(sorted(r[0] for r in respuestas), [200, 422, 422, 422, 422, 422])
        self.assertEqual(len(self.almacenadas()), 1)
        for codigo, cuerpo, _ in respuestas:
            if codigo == 422:
                self.assertIn('client_order_id', cuerpo['message'])
        _, cuenta, _ = self.peticion('POST', '/v1/accounts', {'contact': {'email_address': 'otra@example.com'}})
        ruta = f"/v1/trading/accounts/{cuenta['id']}/orders"
        self.assertEqual(self.peticion('POST', ruta, self.orden)[0], 200)
        self.assertEqual(len(self.almacenadas()), 2)

    def test_client_order_id_obligatorio_y_validacion_decimal(self):
        for cliente in (None, ''):
            self.assertEqual(self.crear(client_order_id=cliente)[0], 422)
        for cantidad in ('NaN', '-1', '0'):
            self.assertEqual(self.crear(qty=cantidad)[0], 400)
        self.assertEqual(self.almacenadas(), [])

    def test_caidas_503_y_500_sin_almacenar(self):
        for modo, esperado in (('caido_503', 503), ('caido_500', 500)):
            self.configurar(modo)
            self.assertEqual(self.crear()[0], esperado)
            self.assertEqual(self.almacenadas(), [])

    def test_timeout_sin_almacenar_incluso_despues_de_esperar(self):
        self.configurar('timeout', timeout=0.12)
        with self.assertRaises((TimeoutError, socket.timeout)):
            self.peticion('POST', self.ruta, self.orden, timeout=0.02)
        self.esperar(lambda: any(fila['modo'] == 'timeout' and fila['duracion_ms'] is not None
                                for fila in self.peticion('GET', '/__control/llamadas')[1]))
        self.assertEqual(self.almacenadas(), [])

    def test_rate_limit_con_retry_after(self):
        self.configurar('rate_limit', retry_after=17)
        codigo, _, cabeceras = self.crear()
        self.assertEqual((codigo, cabeceras['Retry-After']), (429, '17'))
        self.assertEqual(self.almacenadas(), [])

    def test_aceptacion_perdida_finita_y_recuperacion(self):
        self.configurar('aceptada_respuesta_perdida', veces=2)
        for cliente in ('cliente-1', 'cliente-2'):
            with self.assertRaises((RemoteDisconnected, ConnectionResetError)):
                self.crear(client_order_id=cliente)
        self.assertEqual(self.crear(client_order_id='cliente-3')[0], 200)
        self.assertEqual(self.crear(client_order_id='cliente-1')[0], 422)
        codigo, orden, _ = self.peticion('GET', f'{self.ruta}:by_client_order_id?client_order_id=cliente-1')
        self.assertEqual((codigo, orden['filled_qty']), (200, '0'))
        self.assertEqual(len(self.almacenadas()), 3)

    def test_cambio_de_modo_conserva_ordenes_y_lento(self):
        _, orden, _ = self.crear()
        self.configurar('caido_503')
        self.configurar('lento', latencia=0.02)
        inicio = time.monotonic()
        self.assertEqual(self.crear(client_order_id='otra')[0], 200)
        self.assertGreaterEqual(time.monotonic() - inicio, 0.015)
        self.assertEqual(self.almacenadas()[0]['id'], orden['id'])

    def test_transicion_parcial_total_y_cancelacion(self):
        _, orden, _ = self.crear()
        for cantidad, estado in (('4', 'partially_filled'), ('10', 'filled')):
            codigo, actual, _ = self.peticion('POST', '/__control/ejecucion', {
                'cuenta_id': self.cuenta['id'], 'order_id': orden['id'],
                'filled_qty': cantidad, 'filled_avg_price': '228.41'})
            self.assertEqual((codigo, actual['status'], actual['filled_qty']), (200, estado, cantidad))
        self.assertEqual(len(self.peticion('GET', f'{self.ruta}?status=closed')[1]), 1)
        self.assertEqual(self.peticion('GET', self.ruta)[1], [])
        self.assertEqual(self.peticion('DELETE', f"{self.ruta}/{orden['id']}")[0], 422)
        _, segunda, _ = self.crear(client_order_id='cancelar')
        self.assertEqual(self.peticion('DELETE', f"{self.ruta}/{segunda['id']}")[0], 204)
        self.assertEqual(self.peticion('GET', f"{self.ruta}/{segunda['id']}")[1]['status'], 'canceled')

    def test_controles_disponibles_durante_timeout(self):
        self.configurar('timeout', timeout=0.4)
        esperando, liberar = threading.Event(), threading.Event()

        def demora(_segundos):
            esperando.set()
            liberar.wait(timeout=5)

        reloj = SimpleNamespace(monotonic=time.monotonic, sleep=demora)
        with patch('pruebas.alpaca_mock.servidor.time', reloj), ThreadPoolExecutor(max_workers=1) as ejecutor:
            pendiente = ejecutor.submit(self.crear)
            try:
                self.assertTrue(esperando.wait(timeout=2))
                self.assertEqual(self.peticion('GET', '/__control/configuracion')[0], 200)
                self.configurar('ok')
                self.assertFalse(pendiente.done())
                self.assertEqual(self.crear(client_order_id='sin-bloqueo')[0], 200)
            finally:
                liberar.set()
            self.assertEqual(pendiente.result()[0], 504)
        self.assertEqual(len(self.almacenadas()), 1)

    def test_operaciones_independientes_token_y_cuentas(self):
        self.configurar('caido_503', operacion='autenticacion')
        self.assertEqual(self.peticion('POST', '/v1/oauth2/token')[0], 503)
        self.assertEqual(self.crear()[0], 200)
        self.configurar('ok', operacion='autenticacion')
        self.assertEqual(self.peticion('POST', '/v1/oauth2/token')[1]['token_type'], 'Bearer')
        self.configurar('caido_500', operacion='consultar_orden')
        self.assertEqual(self.peticion('GET', self.ruta)[0], 500)
        consulta = urlencode({'query': 'qa@example.com'})
        self.assertEqual(self.peticion('GET', f'/v1/accounts?{consulta}')[1], [self.cuenta])
        self.assertEqual(self.peticion('GET', f"/v1/accounts/{self.cuenta['id']}")[1], self.cuenta)
        duplicada = self.peticion('POST', '/v1/accounts', {'contact': {'email_address': 'qa@example.com'}})
        self.assertEqual(duplicada[0], 409)

    def test_evidencias_sin_secretos_y_reinicio(self):
        self.crear()
        self.esperar(lambda: self.registro.exists() and '"creada": true' in self.registro.read_text(encoding='utf-8'))
        texto = self.registro.read_text(encoding='utf-8')
        for secreto in ('secreto-no-registrar', 'qa@example.com', 'Authorization', 'access_token'):
            self.assertNotIn(secreto, texto)
        registros = [json.loads(linea) for linea in texto.splitlines()]
        registro = next(r for r in registros if r['creada'])
        self.assertEqual(registro['codigo_http'], 200)
        self.assertIsNotNone(registro['duracion_ms'])
        self.assertEqual(registro['client_order_id'], self.orden['client_order_id'])
        self.assertEqual(self.peticion('POST', '/__control/reiniciar')[0], 200)
        self.assertEqual(self.almacenadas(), [])
        self.assertEqual(self.peticion('GET', '/v1/accounts')[1], [])
        self.assertTrue(all(p['modo'] == 'ok' for p in self.peticion('GET', '/__control/configuracion')[1].values()))

    def test_reinicio_invalida_creacion_lenta_en_curso(self):
        self.configurar('lento', latencia=0.15)
        with ThreadPoolExecutor(max_workers=1) as ejecutor:
            pendiente = ejecutor.submit(self.crear)
            self.esperar(lambda: any(fila['modo'] == 'lento'
                                    for fila in self.peticion('GET', '/__control/llamadas')[1]))
            self.peticion('POST', '/__control/reiniciar')
            self.assertEqual(pendiente.result()[0], 409)
        self.assertEqual(self.almacenadas(), [])

    def test_configuracion_invalida_no_cambia_politica(self):
        for opciones in ({'modo': 'desconocido'}, {'timeout': -1}, {'veces': -1},
                         {'retry_after': True}, {'latencia': 'lenta'}, {'extra': 1}):
            datos = {'operacion': 'crear_orden', **opciones}
            self.assertEqual(self.peticion('POST', '/__control/configuracion', datos)[0], 400)
        self.assertEqual(self.crear()[0], 200)


if __name__ == '__main__':
    unittest.main()
