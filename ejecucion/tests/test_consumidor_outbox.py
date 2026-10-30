import json
from unittest import mock

from django.test import TestCase

from ejecucion.management.commands.consumir_eventos import procesar_mensaje
from ejecucion.mensajeria.sobre import crear_sobre, serializar
from ejecucion.models import CuentaBroker, OutboxEvento
from ejecucion.servicios.cuentas import publicar_outbox

from .datos import sobre_usuario_registrado


def _metodo():
    return mock.Mock(delivery_tag=7)


class ConsumidorTests(TestCase):
    def test_usuario_registrado_hace_ack_tras_guardar(self):
        canal = mock.Mock()

        procesar_mensaje(canal, _metodo(), None, serializar(sobre_usuario_registrado()))

        self.assertEqual(CuentaBroker.objects.count(), 1)
        canal.basic_ack.assert_called_once_with(delivery_tag=7)
        canal.basic_nack.assert_not_called()

    def test_duplicado_hace_ack_sin_crear_otra_cuenta(self):
        canal = mock.Mock()
        cuerpo = serializar(sobre_usuario_registrado())

        procesar_mensaje(canal, _metodo(), None, cuerpo)
        procesar_mensaje(canal, _metodo(), None, cuerpo)

        self.assertEqual(CuentaBroker.objects.count(), 1)
        self.assertEqual(canal.basic_ack.call_count, 2)

    def test_sobre_invalido_se_descarta(self):
        canal = mock.Mock()

        procesar_mensaje(canal, _metodo(), None, b'{"no": "es un sobre"}')

        canal.basic_nack.assert_called_once_with(delivery_tag=7, requeue=False)
        self.assertFalse(CuentaBroker.objects.exists())

    def test_otro_tipo_se_ignora(self):
        canal = mock.Mock()

        procesar_mensaje(canal, _metodo(), None, serializar(crear_sobre('OtroEvento', {})))

        canal.basic_ack.assert_called_once_with(delivery_tag=7)
        self.assertFalse(CuentaBroker.objects.exists())

    @mock.patch('ejecucion.management.commands.consumir_eventos.time.sleep')
    @mock.patch('ejecucion.management.commands.consumir_eventos.registrar_usuario', side_effect=RuntimeError('bd caída'))
    def test_error_temporal_reencola(self, _registrar, _sleep):
        canal = mock.Mock()

        with self.assertLogs('ejecucion.management.commands.consumir_eventos', 'ERROR'):
            procesar_mensaje(canal, _metodo(), None, serializar(sobre_usuario_registrado()))

        canal.basic_nack.assert_called_once_with(delivery_tag=7, requeue=True)
        canal.basic_ack.assert_not_called()


class PublicarOutboxTests(TestCase):
    def _crear_evento(self):
        sobre = crear_sobre('CuentaBrokerCreada', {'usuarioId': 'x'})
        return OutboxEvento.objects.create(id=sobre['eventId'], tipo='CuentaBrokerCreada', payload=sobre)

    def test_publica_y_marca(self):
        evento = self._crear_evento()
        publicar = mock.Mock()

        self.assertEqual(publicar_outbox(publicar), 1)

        publicar.assert_called_once_with('CuentaBrokerCreada', evento.payload, str(evento.id))
        evento.refresh_from_db()
        self.assertIsNotNone(evento.publicado_en)
        self.assertEqual(publicar_outbox(publicar), 0)  # no se publica dos veces

    def test_error_no_marca_como_publicado(self):
        evento = self._crear_evento()
        publicar = mock.Mock(side_effect=ConnectionError('rabbit caído'))

        with self.assertLogs('ejecucion.servicios.cuentas', 'ERROR'), self.assertRaises(ConnectionError):
            publicar_outbox(publicar)

        evento.refresh_from_db()
        self.assertIsNone(evento.publicado_en)
        self.assertEqual(evento.intentos_publicacion, 1)

    def test_payload_es_json_serializable(self):
        evento = self._crear_evento()
        self.assertEqual(json.loads(serializar(evento.payload))['tipo'], 'CuentaBrokerCreada')
