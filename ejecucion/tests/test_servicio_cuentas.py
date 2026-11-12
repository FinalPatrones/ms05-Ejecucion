from datetime import timedelta
from unittest import mock

from django.test import TestCase, override_settings
from django.utils import timezone

from ejecucion.broker.falso import BrokerCuentasFalso
from ejecucion.broker.puertos import ResultadoCreacion
from ejecucion.models import CuentaBroker, EventoOutbox
from ejecucion.servicios.cuentas import calcular_backoff, procesar_pendientes, registrar_usuario

from .datos import sobre_usuario_registrado


class ProcesarPendientesTests(TestCase):
    def setUp(self):
        self.sobre = sobre_usuario_registrado()
        registrar_usuario(self.sobre)
        self.cuenta = CuentaBroker.objects.get()

    def test_exito_activa_la_cuenta_y_escribe_el_outbox(self):  # CA1, CA4
        broker = BrokerCuentasFalso('ok', estado_broker='SUBMITTED')

        self.assertEqual(procesar_pendientes(broker), 1)

        self.cuenta.refresh_from_db()
        self.assertEqual(self.cuenta.estado, CuentaBroker.Estado.ACTIVA)
        self.assertIsNotNone(self.cuenta.alpaca_account_id)
        self.assertEqual(self.cuenta.estado_alpaca, 'SUBMITTED')
        self.assertIsNone(self.cuenta.datos_registro)  # no quedan datos sensibles
        evento = EventoOutbox.objects.get()
        self.assertEqual(evento.tipo, 'CuentaBrokerCreada')
        self.assertIsNone(evento.publicado_en)
        self.assertEqual(evento.payload['eventId'], str(evento.event_id))
        # Sobre plano con los campos de E15 que lee ms01.
        self.assertNotIn('datos', evento.payload)
        self.assertEqual(evento.payload['usuarioId'], str(self.cuenta.usuario_id))
        self.assertEqual(evento.payload['cuentaExternaId'], str(self.cuenta.alpaca_account_id))
        self.assertEqual(evento.payload['estado'], 'SUBMITTED')
        self.assertEqual(evento.payload['productor'], 'ms05')
        self.assertEqual(broker.llamadas[0]['correo'], 'ana.perez@example.com')

    def test_5xx_sube_intentos_y_aplica_backoff(self):  # CA2
        ahora = timezone.now()
        with mock.patch('ejecucion.servicios.cuentas.timezone.now', return_value=ahora):
            procesar_pendientes(BrokerCuentasFalso('5xx'))

        self.cuenta.refresh_from_db()
        self.assertEqual(self.cuenta.estado, CuentaBroker.Estado.PENDIENTE)
        self.assertEqual(self.cuenta.intentos, 1)
        self.assertEqual(self.cuenta.proximo_intento_en, ahora + timedelta(seconds=2))
        self.assertIn('503', self.cuenta.ultimo_error)
        self.assertFalse(EventoOutbox.objects.exists())

    def test_5xx_repetido_duplica_la_espera(self):  # CA2
        CuentaBroker.objects.filter(pk=self.cuenta.pk).update(intentos=4)
        ahora = timezone.now()
        with mock.patch('ejecucion.servicios.cuentas.timezone.now', return_value=ahora):
            procesar_pendientes(BrokerCuentasFalso('5xx'))

        self.cuenta.refresh_from_db()
        self.assertEqual(self.cuenta.intentos, 5)
        self.assertEqual(self.cuenta.proximo_intento_en, ahora + timedelta(seconds=32))

    def test_no_reintenta_antes_de_tiempo(self):
        broker = BrokerCuentasFalso('5xx')
        procesar_pendientes(broker)
        procesar_pendientes(broker)  # inmediatamente: aún no toca
        self.assertEqual(len(broker.llamadas), 1)

    def test_tras_fallo_temporal_se_reintenta_y_activa(self):  # CA2 → CA1
        procesar_pendientes(BrokerCuentasFalso('5xx'))
        CuentaBroker.objects.filter(pk=self.cuenta.pk).update(proximo_intento_en=timezone.now())

        procesar_pendientes(BrokerCuentasFalso('ok'))

        self.cuenta.refresh_from_db()
        self.assertEqual(self.cuenta.estado, CuentaBroker.Estado.ACTIVA)
        self.assertEqual(self.cuenta.ultimo_error, '')

    def test_4xx_rechaza_sin_reintentar(self):  # CA3
        broker = BrokerCuentasFalso('4xx')
        procesar_pendientes(broker)

        self.cuenta.refresh_from_db()
        self.assertEqual(self.cuenta.estado, CuentaBroker.Estado.RECHAZADA)
        self.assertEqual(self.cuenta.ultimo_error, 'identity.tax_id no es válido')
        # Se avisa el rechazo (E15 REJECTED) para que el usuario corrija el documento.
        [evento] = EventoOutbox.objects.all()
        self.assertEqual((evento.payload['estado'], evento.payload['cuentaExternaId'], evento.payload['campos'],
                          evento.payload['interno']), ('REJECTED', None, ['numeroDocumento'], False))

        CuentaBroker.objects.filter(pk=self.cuenta.pk).update(proximo_intento_en=timezone.now())
        procesar_pendientes(broker)
        self.assertEqual(len(broker.llamadas), 1)

    def test_429_respeta_retry_after(self):
        ahora = timezone.now()
        with mock.patch('ejecucion.servicios.cuentas.timezone.now', return_value=ahora):
            procesar_pendientes(BrokerCuentasFalso('429', retry_after=45))

        self.cuenta.refresh_from_db()
        self.assertEqual(self.cuenta.intentos, 1)
        self.assertEqual(self.cuenta.proximo_intento_en, ahora + timedelta(seconds=45))

    def test_cuenta_del_broker_ya_asociada_a_otro_usuario_queda_rechazada(self):
        id_alpaca = '11111111-1111-1111-1111-111111111111'
        CuentaBroker.objects.create(
            usuario_id='22222222-2222-2222-2222-222222222222', alpaca_account_id=id_alpaca,
            estado=CuentaBroker.Estado.ACTIVA)
        broker = mock.Mock()
        broker.crear_cuenta.return_value = ResultadoCreacion.ok(id_alpaca, 'ACTIVE')

        procesar_pendientes(broker)

        self.cuenta.refresh_from_db()
        self.assertEqual(self.cuenta.estado, CuentaBroker.Estado.RECHAZADA)
        self.assertIsNone(self.cuenta.alpaca_account_id)
        # Solo el aviso del rechazo (el usuario debe cambiar el correo), no CuentaBrokerCreada exitoso.
        [evento] = EventoOutbox.objects.all()
        self.assertEqual((evento.payload['estado'], evento.payload['campos']), ('REJECTED', ['correo']))


class BackoffTests(TestCase):
    def test_crece_exponencialmente(self):
        self.assertEqual([calcular_backoff(i) for i in range(1, 6)], [2, 4, 8, 16, 32])

    @override_settings(BACKOFF_TOPE_SEGUNDOS=3600)
    def test_tiene_tope(self):
        self.assertEqual(calcular_backoff(12), 3600)
        self.assertEqual(calcular_backoff(500), 3600)
