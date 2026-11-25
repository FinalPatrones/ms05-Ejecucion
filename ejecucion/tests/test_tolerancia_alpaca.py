"""HTTP real local y persistencia: regresión y defectos conocidos de AUD-186.

Ejecutar con --settings=config.settings_qa. La guardia bloquea DNS/conexiones ajenos
al mock incluso ante proxies o redirecciones. No prueba conciliación financiera.
"""

# Se inspecciona el transporte solo para cerrar recursos, precalentar OAuth2 y reducir timeouts.
# pylint: disable=protected-access

import copy
import json
import os
import socket
import threading
import time
import unittest
import uuid
from datetime import timedelta
from decimal import Decimal
from unittest import mock

import httpx
from django.conf import settings
from django.db import connection
from django.test import TestCase
from django.utils import timezone

from ejecucion.broker.fabrica import obtener_broker
from ejecucion.models import CuentaBroker, EventoOutbox, OrdenExterna
from ejecucion.servicios.ordenes import procesar_envios, registrar_orden_lista, seguir_ordenes
from ejecucion.tests.test_ordenes import orden_lista
from pruebas.alpaca_mock.servidor import Manejador, ServidorMock

# Se omite antes de que Django planifique la BD si se descubre desde el runner habitual.
if settings.SETTINGS_MODULE != 'config.settings_qa':
    raise unittest.SkipTest('AUD-186 requiere --settings=config.settings_qa (BD exclusiva en memoria)')


class BaseTolerancia(TestCase):
    """Una instancia de mock, cliente real, reloj y estado nuevos por cada prueba."""

    # Solo la prueba inspecciona el transporte para cerrarlo y medir su timeout.
    # pylint: disable=protected-access,too-many-instance-attributes

    def setUp(self):
        self.assertEqual(connection.vendor, 'sqlite')
        self.assertIn('memory', connection.settings_dict['NAME'])
        self.servidor = ServidorMock(('127.0.0.1', 0))
        self.servidor.daemon_threads = False
        self.addCleanup(self.servidor.server_close)
        self.hilo = threading.Thread(target=self.servidor.serve_forever, kwargs={'poll_interval': 0.01})
        self.hilo.start()
        self.addCleanup(self._detener)
        self.destinos = {self.servidor.server_address}
        self._aislar_red()
        base_url = f'http://127.0.0.1:{self.servidor.server_port}'
        self.override = self.settings(
            ALPACA_BASE_URL=base_url, ALPACA_TOKEN_URL=f'{base_url}/v1/oauth2/token',
            ALPACA_CLIENT_ID='qa-ficticio', ALPACA_CLIENT_SECRET='qa-ficticio',
            BROKER_CUENTAS_BACKEND='alpaca', BROKER_EJECUCION_BACKEND='alpaca',
            ALPACA_TIMEOUT_SEGUNDOS=1.0, ORDENES_INTENTOS_MAXIMOS=5,
        )
        self.override.enable()
        self.addCleanup(self.override.disable)
        self.control = httpx.Client(base_url=base_url, trust_env=False, timeout=3)
        self.addCleanup(self.control.close)
        self.broker = obtener_broker()
        self.addCleanup(self.broker.cliente._http.close)
        cuenta = self.http('POST', '/v1/accounts', {'contact': {'email_address': 'qa@example.com'}})
        self.cuenta_id = cuenta['id']
        usuario = uuid.uuid4()
        CuentaBroker.objects.create(usuario_id=usuario, alpaca_account_id=self.cuenta_id,
                                    estado=CuentaBroker.Estado.ACTIVA, estado_alpaca='ACTIVE')
        self.sobre = orden_lista(usuario)
        registrar_orden_lista(self.sobre)
        self.orden = OrdenExterna.objects.get()
        # Se fija después de insertar: el default DateTimeField ya guardó su instante real.
        self.instante = timezone.now()
        reloj = mock.patch('ejecucion.servicios.servicio_ejecucion.timezone.now', side_effect=lambda: self.instante)
        reloj.start()
        self.addCleanup(reloj.stop)
        self.observaciones = []

    def _detener(self):
        self.servidor.shutdown()
        self.hilo.join(timeout=3)

    def _aislar_red(self):
        conectar = socket.socket.connect
        conectar_ex = socket.socket.connect_ex
        resolver = socket.getaddrinfo

        def comprobar(direccion):
            if not isinstance(direccion, tuple) or direccion[:2] not in self.destinos:
                raise AssertionError('QA bloqueó una conexión fuera de los puertos locales autorizados')

        def connect(sock, direccion):
            comprobar(direccion)
            return conectar(sock, direccion)

        def connect_ex(sock, direccion):
            comprobar(direccion)
            return conectar_ex(sock, direccion)

        def getaddrinfo(host, puerto, *args, **kwargs):
            comprobar((host, int(puerto)))
            return resolver(host, puerto, *args, **kwargs)

        # Evita que HTTPX herede proxies; la guardia se mantiene aunque se introduzca otro.
        entorno = {k: v for k, v in os.environ.items() if not k.lower().endswith('_proxy')}
        for parche in (mock.patch.dict(os.environ, entorno, clear=True),
                       mock.patch.object(socket.socket, 'connect', connect),
                       mock.patch.object(socket.socket, 'connect_ex', connect_ex),
                       mock.patch.object(socket, 'getaddrinfo', getaddrinfo)):
            parche.start()
            self.addCleanup(parche.stop)

    def http(self, metodo, ruta, datos=None):
        respuesta = self.control.request(metodo, ruta, json=datos)
        respuesta.raise_for_status()
        return respuesta.json()

    def modo(self, modo, operacion='crear_orden', **opciones):
        return self.http('POST', '/__control/configuracion',
                         {'operacion': operacion, 'modo': modo, 'veces': None, **opciones})

    def externas(self):
        return self.http('GET', '/__control/ordenes')

    def enviar(self):
        inicio = time.monotonic()
        cantidad = procesar_envios(self.broker)
        self.orden.refresh_from_db()
        self.observaciones.append({
            'reloj_controlado': self.instante.isoformat(), 'procesadas': cantidad,
            'duracion_flujo_ms': round((time.monotonic() - inicio) * 1000, 3),
            'estado': self.orden.estado, 'intentos': self.orden.intentos,
            'proximo_intento_en': self.orden.proximo_intento_en.isoformat(),
            'espera_programada_s': (self.orden.proximo_intento_en - self.instante).total_seconds(),
        })
        return cantidad

    def avanzar(self):
        self.orden.refresh_from_db()
        self.instante = max(self.instante, self.orden.proximo_intento_en)

    def ejecucion(self, cantidad):
        self.orden.refresh_from_db()
        return self.http('POST', '/__control/ejecucion', {
            'cuenta_id': self.cuenta_id, 'order_id': self.orden.alpaca_order_id,
            'filled_qty': cantidad, 'filled_avg_price': '228.41',
        })

    def rechazos(self):
        return EventoOutbox.objects.filter(tipo='OrdenRechazada')

    def tearDown(self):
        # server_close espera peticiones (también timeouts) para registrar duración final real.
        self._detener()
        self.servidor.server_close()
        self.orden.refresh_from_db()
        with self.servidor.estado.candado:
            llamadas = copy.deepcopy(self.servidor.estado.llamadas)
            externas = copy.deepcopy(list(self.servidor.estado.ordenes.values()))
        evidencia = {
            'prueba': self.id().rsplit('.', 1)[-1], 'orden_id': str(self.orden.orden_id),
            'orden_externa_id': self.orden.alpaca_order_id, 'estado': self.orden.estado,
            'intentos': self.orden.intentos, 'cantidad_ejecutada': str(self.orden.cantidad_ejecutada),
            'intentos_observados': self.observaciones, 'ordenes_mock': externas,
            'llamadas_http': [fila for fila in llamadas if not fila['ruta'].startswith('/__control/')],
            'outbox': list(EventoOutbox.objects.values('tipo', 'payload')),
        }
        print('EVIDENCIA_TF ' + json.dumps(evidencia, default=str, ensure_ascii=False), flush=True)
        super().tearDown()


class RegresionAlpacaTests(BaseTolerancia):
    def test_tf01_aceptada_no_equivale_a_ejecutada(self):
        self.assertEqual(self.enviar(), 1)
        externas = self.externas()
        self.assertEqual(len(externas), 1)
        self.assertEqual(externas[0]['client_order_id'], str(self.orden.orden_id))
        self.assertEqual(self.orden.alpaca_order_id, externas[0]['id'])
        self.assertEqual((self.orden.estado, self.orden.cantidad_ejecutada), ('ENVIADA', Decimal('0')))
        self.assertEqual(externas[0]['filled_qty'], '0')
        self.assertFalse(EventoOutbox.objects.filter(tipo='OrdenEjecutada').exists())

    def test_tf02_503_conserva_pendiente(self):
        self.modo('caido_503')
        self.enviar()
        self.assertEqual((self.orden.estado, self.orden.intentos), ('POR_ENVIAR', 1))
        self.assertEqual(self.orden.proximo_intento_en, self.instante + timedelta(seconds=2))
        self.assertEqual(self.externas(), [])
        self.assertFalse(self.rechazos().exists())

    def test_tf03_backoff_y_no_adelantar_intentos(self):
        self.modo('caido_503')
        for intentos, espera in enumerate((2, 4, 8, 16), start=1):
            self.assertEqual(self.enviar(), 1)
            self.assertEqual(self.orden.intentos, intentos)
            self.assertEqual(self.orden.proximo_intento_en, self.instante + timedelta(seconds=espera))
            self.instante = self.orden.proximo_intento_en - timedelta(microseconds=1)
            with self.servidor.estado.candado:
                antes = len(self.servidor.estado.llamadas)
            self.assertEqual(self.enviar(), 0)
            with self.servidor.estado.candado:
                self.assertEqual(len(self.servidor.estado.llamadas), antes)
            self.assertEqual(self.orden.intentos, intentos)
            self.avanzar()

    def test_tf04_timeout_http_real(self):
        # El token se obtiene antes de reducir el timeout: se mide la petición de órdenes.
        self.broker.cliente._obtener_token()
        self.broker.cliente._http.timeout = httpx.Timeout(0.05)
        self.modo('timeout', timeout=0.3)
        self.enviar()
        self.assertEqual((self.orden.estado, self.orden.intentos), ('POR_ENVIAR', 1))
        self.assertIn('ReadTimeout', self.orden.ultimo_error)
        self.assertEqual(self.orden.proximo_intento_en, self.instante + timedelta(seconds=2))
        self.assertEqual(self.externas(), [])
        self.assertFalse(self.rechazos().exists())

    def test_tf05_conexion_rechazada(self):
        self.broker.cliente._obtener_token()
        # Puerto reservado pero sin listen: rechaza sin carrera con otro servicio local.
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as reservado:
            reservado.bind(('127.0.0.1', 0))
            direccion = reservado.getsockname()
            self.destinos.add(direccion)
            with self.settings(ALPACA_BASE_URL=f'http://127.0.0.1:{direccion[1]}'):
                self.broker = obtener_broker()
                self.addCleanup(self.broker.cliente._http.close)
                # OAuth2 sigue disponible en el mock; falla la conexión de la orden.
                self.broker.cliente._obtener_token()
                self.enviar()
        self.assertEqual((self.orden.estado, self.orden.intentos), ('POR_ENVIAR', 1))
        self.assertIn('ConnectError', self.orden.ultimo_error)
        self.assertEqual(self.orden.proximo_intento_en, self.instante + timedelta(seconds=2))
        self.assertEqual(self.externas(), [])

    def test_tf06_recuperacion_temprana(self):
        self.modo('caido_503')
        for _ in range(2):
            self.enviar()
            self.avanzar()
        self.modo('ok')
        self.enviar()
        self.assertEqual(self.orden.estado, 'ENVIADA')
        self.assertEqual(len(self.externas()), 1)
        self.assertEqual(self.enviar(), 0)
        self.assertFalse(self.rechazos().exists())

    def test_tf07_agotamiento_y_recuperacion_tardia(self):
        self.modo('caido_503')
        for _ in range(settings.ORDENES_INTENTOS_MAXIMOS):
            self.enviar()
            self.avanzar()
        self.assertEqual((self.orden.estado, self.orden.intentos), ('FALLIDA', 5))
        self.assertEqual(self.rechazos().count(), 1)
        self.assertEqual(self.rechazos().get().payload['origen'], 'ENVIO')
        self.modo('ok')
        self.instante += timedelta(hours=1)
        self.assertEqual(self.enviar(), 0)
        self.assertEqual(self.orden.estado, 'FALLIDA')
        self.assertEqual(self.externas(), [])
        self.assertEqual(self.rechazos().count(), 1)

    def test_tf08_respuesta_perdida_recuperada_por_id(self):
        self.modo('aceptada_respuesta_perdida', veces=1)
        self.enviar()
        self.assertEqual((self.orden.estado, self.orden.intentos), ('POR_ENVIAR', 1))
        self.assertEqual(self.orden.alpaca_order_id, '')
        externa = self.externas()[0]
        self.avanzar()
        self.enviar()
        self.assertEqual((self.orden.estado, self.orden.alpaca_order_id), ('ENVIADA', externa['id']))
        self.assertEqual(len(self.externas()), 1)
        self.assertFalse(self.rechazos().exists())
        with self.servidor.estado.candado:
            self.assertTrue(any(fila['ruta'].endswith(':by_client_order_id')
                                and fila['codigo_http'] == 200 for fila in self.servidor.estado.llamadas))

    def test_tf12_seguimiento_sin_ejecuciones_duplicadas(self):
        self.enviar()
        self.ejecucion('4')
        self.assertEqual(seguir_ordenes(self.broker), 1)
        self.orden.refresh_from_db()
        self.assertEqual((self.orden.estado, self.orden.cantidad_ejecutada), ('PARCIAL', Decimal('4')))
        self.assertEqual(seguir_ordenes(self.broker), 0)
        self.modo('caido_503', operacion='consultar_orden')
        self.ejecucion('10')
        self.assertEqual(seguir_ordenes(self.broker), 0)
        self.orden.refresh_from_db()
        self.assertEqual(self.orden.cantidad_ejecutada, Decimal('4'))
        self.modo('ok', operacion='consultar_orden')
        self.assertEqual(seguir_ordenes(self.broker), 1)
        self.assertEqual(seguir_ordenes(self.broker), 0)
        self.orden.refresh_from_db()
        self.assertEqual((self.orden.estado, self.orden.cantidad_ejecutada), ('EJECUTADA', Decimal('10')))
        eventos = list(EventoOutbox.objects.order_by('creado_en').values_list('tipo', 'payload'))
        self.assertEqual([tipo for tipo, _ in eventos], ['OrdenEjecucionParcial', 'OrdenEjecutada'])
        self.assertEqual([datos['cantidadEjecutada'] for _, datos in eventos], ['4', '6'])
        self.assertEqual([datos['cantidadAcumulada'] for _, datos in eventos], ['4', '10'])
        self.assertEqual(len({datos['ejecucionId'] for _, datos in eventos}), 2)


class DefectosConocidosAlpacaTests(BaseTolerancia):
    """Se exige el comportamiento seguro, no se acomoda la expectativa al defecto."""

    @unittest.expectedFailure
    def test_tf09_defecto_aceptacion_perdida_ultimo_intento(self):
        """D-01: retirar expectedFailure al conciliar resultado ambiguo antes de rechazar."""
        self.modo('caido_503')
        for _ in range(settings.ORDENES_INTENTOS_MAXIMOS - 1):
            self.enviar()
            self.avanzar()
        self.modo('aceptada_respuesta_perdida', veces=1)
        self.enviar()
        self.modo('ok')
        self.instante += timedelta(minutes=1)
        self.enviar()
        seguir_ordenes(self.broker)
        externa = self.externas()[0]
        self.orden.refresh_from_db()
        self.assertEqual({
            'rechazos': self.rechazos().count(), 'externa_vinculada': self.orden.alpaca_order_id == externa['id'],
            'abierta': self.orden.estado in OrdenExterna.ABIERTAS,
        }, {'rechazos': 0, 'externa_vinculada': True, 'abierta': True})

    @unittest.expectedFailure
    def test_tf10_defecto_retry_after_ignorado(self):
        """D-02: retirar expectedFailure cuando los envíos respeten Retry-After."""
        self.modo('rate_limit', retry_after=17)
        self.enviar()
        self.assertEqual((self.orden.estado, self.orden.intentos), ('POR_ENVIAR', 1))
        self.assertGreaterEqual(self.orden.proximo_intento_en, self.instante + timedelta(seconds=17))

    def _duplicado_con_consulta_caida(self, modo):
        self.modo('aceptada_respuesta_perdida', veces=1)
        self.enviar()
        self.modo(modo, operacion='consultar_orden')
        self.avanzar()
        self.enviar()
        self.assertEqual(len(self.externas()), 1)
        self.assertEqual((self.orden.estado, self.rechazos().count()), ('POR_ENVIAR', 0))

    @unittest.expectedFailure
    def test_tf11_defecto_consulta_duplicado_503(self):
        """D-03: retirar expectedFailure si el fallo temporal de recuperación se reprograma."""
        self._duplicado_con_consulta_caida('caido_503')

    @unittest.expectedFailure
    def test_tf11_defecto_consulta_duplicado_429(self):
        """D-03: también debe reintentar la recuperación limitada por 429."""
        self._duplicado_con_consulta_caida('rate_limit')


class AislamientoAlpacaTests(BaseTolerancia):
    def test_bloquea_destinos_heredados_antes_de_resolver_dns(self):
        for url in ('https://broker-api.sandbox.alpaca.markets', 'http://127.0.0.1:8105'):
            with self.subTest(url=url), self.assertRaisesRegex(AssertionError, 'QA bloqueó'):
                self.control.get(url)

    def test_bloquea_redireccion_fuera_del_mock(self):
        # Inyección exclusiva de este caso: el mismo servidor local responde un 302 real.
        original = Manejador._broker

        def redirigir(manejador, datos):
            if manejador.ruta == '/redireccion':
                manejador._responder(302, cabeceras={'Location': 'http://192.0.2.1/qa-prohibido'})
            else:
                original(manejador, datos)

        with mock.patch.object(Manejador, '_broker', redirigir):
            with self.assertRaisesRegex(AssertionError, 'QA bloqueó'):
                self.control.get('/redireccion', follow_redirects=True)
