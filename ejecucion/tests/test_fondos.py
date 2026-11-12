"""Compensación de la saga de fondos: un rechazo del broker publica TransferenciaRechazada."""

import io
import uuid
from decimal import Decimal

from django.core.management import call_command
from django.test import TestCase

from ejecucion.broker.falso import BrokerOrdenesFalso
from ejecucion.mensajeria.sobre import crear_sobre, leer_sobre, serializar
from ejecucion.models import CuentaBroker, EventoOutbox, Transferencia
from ejecucion.servicios.fondos import (
    TRANSFERENCIA_RECHAZADA,
    procesar_transferencias,
    publicar_rechazos_pendientes,
    registrar_fondos,
)


def rechazos():
    return [e.payload for e in EventoOutbox.objects.filter(tipo=TRANSFERENCIA_RECHAZADA).order_by('creado_en')]


class CompensacionFondosTests(TestCase):
    def setUp(self):
        self.usuario = uuid.uuid4()
        self.cuenta = CuentaBroker.objects.create(usuario_id=self.usuario, alpaca_account_id=uuid.uuid4(),
                                                  estado=CuentaBroker.Estado.ACTIVA, estado_alpaca='ACTIVE')

    def fondos(self, tipo='FondosDepositados', monto='1000000.00'):
        movimiento = str(uuid.uuid4())
        registrar_fondos(leer_sobre(serializar(crear_sobre(tipo, {
            'movimientoId': movimiento, 'usuarioId': str(self.usuario), 'monto': monto}))))
        return movimiento

    def test_un_rechazo_del_broker_publica_la_compensacion(self):
        movimiento = self.fondos()
        self.assertEqual(procesar_transferencias(BrokerOrdenesFalso(modo_orden='rechazo')), 1)
        t = Transferencia.objects.get()
        self.assertEqual(t.estado, Transferencia.Estado.RECHAZADA)
        self.assertIn('50000', t.ultimo_error)
        [evento] = rechazos()
        self.assertEqual(evento['tipo'], TRANSFERENCIA_RECHAZADA)
        self.assertEqual(evento['productor'], 'ms05')
        self.assertEqual((evento['movimientoId'], evento['usuarioId'], evento['operacion'], evento['monto'],
                          evento['codigo']), (movimiento, str(self.usuario), 'DEPOSITO', '1000000.00', '403'))
        # No se vuelve a intentar ni a publicar.
        self.assertEqual(procesar_transferencias(BrokerOrdenesFalso(modo_orden='rechazo')), 0)
        self.assertEqual(len(rechazos()), 1)

    def test_un_retiro_rechazado_se_publica_como_retiro(self):
        self.fondos('FondosRetirados', '25')
        procesar_transferencias(BrokerOrdenesFalso(modo_orden='rechazo'))
        self.assertEqual(rechazos()[0]['operacion'], 'RETIRO')

    def test_con_la_cuenta_rechazada_no_reintenta_y_compensa(self):
        self.cuenta.estado = CuentaBroker.Estado.RECHAZADA
        self.cuenta.save()
        self.fondos(monto='10000')
        broker = BrokerOrdenesFalso()
        procesar_transferencias(broker)
        self.assertEqual(broker.transferencias, [])
        t = Transferencia.objects.get()
        self.assertEqual((t.estado, t.intentos), (Transferencia.Estado.RECHAZADA, 0))
        self.assertEqual(rechazos()[0]['codigo'], 'CUENTA_RECHAZADA')

    def test_las_fallas_temporales_siguen_reintentando_sin_compensar(self):
        self.fondos()
        procesar_transferencias(BrokerOrdenesFalso(modo_orden='5xx'))
        t = Transferencia.objects.get()
        self.assertEqual((t.estado, t.intentos), (Transferencia.Estado.PENDIENTE, 1))
        self.assertEqual(rechazos(), [])

    def test_compensa_una_sola_vez_los_rechazos_anteriores(self):
        viejo = Transferencia.objects.create(movimiento_id=uuid.uuid4(), usuario_id=self.usuario,
                                             direccion='INCOMING', monto=Decimal('10000'),
                                             estado=Transferencia.Estado.RECHAZADA,
                                             ultimo_error='maximum number of ACH transfers allowed is 1')
        salida = io.StringIO()
        call_command('compensar_transferencias', stdout=salida)
        self.assertIn('1 por compensar', salida.getvalue())
        self.assertEqual(rechazos(), [])

        call_command('compensar_transferencias', '--aplicar', stdout=salida)
        [evento] = rechazos()
        self.assertEqual((evento['movimientoId'], evento['codigo'], evento['monto']),
                         (str(viejo.movimiento_id), 'RECHAZO_PREVIO', '10000.00'))
        self.assertIn('ACH', evento['motivo'])
        self.assertEqual(publicar_rechazos_pendientes(), 0)
