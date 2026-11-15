import uuid
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from ejecucion.broker.falso import BrokerOrdenesFalso
from ejecucion.management.commands.consumir_eventos import procesar_mensaje
from ejecucion.mensajeria.sobre import SobreInvalido, crear_sobre, leer_sobre, serializar
from ejecucion.models import CuentaBroker, EventoOutbox, OrdenExterna, Transferencia
from ejecucion.servicios.fondos import procesar_transferencias, registrar_fondos
from ejecucion.servicios.ordenes import procesar_envios, registrar_orden_lista, seguir_ordenes


def orden_lista(usuario, cantidad='10', tipo='MARKET', **cambios):
    datos = {
        'ordenId': str(uuid.uuid4()), 'usuarioId': str(usuario), 'mercadoCodigo': 'NASDAQ', 'ticker': 'AAPL',
        'lado': 'COMPRA', 'tipoOrden': tipo, 'cantidad': cantidad, 'moneda': 'USD',
        'reservaId': str(uuid.uuid4()), 'clientOrderId': None,
        'precioLimite': '228.50' if tipo == 'LIMIT' else None, 'precioStop': None,
    }
    if tipo == 'STOP_LOSS':
        datos.update(lado='VENTA', precioStop='210.25')
    if tipo == 'TAKE_PROFIT':
        datos.update(lado='VENTA', precioLimite='250.00')
    datos.update(cambios)
    # Así llega por inf02: sobre plano leído con leer_sobre.
    return leer_sobre(serializar(crear_sobre('OrdenLista', datos)))

def eventos(tipo):
    return [e.payload for e in EventoOutbox.objects.filter(tipo=tipo).order_by('creado_en')]


class OrdenesTests(TestCase):
    def setUp(self):
        self.usuario = uuid.uuid4()
        CuentaBroker.objects.create(usuario_id=self.usuario, alpaca_account_id=uuid.uuid4(),
                                    estado=CuentaBroker.Estado.ACTIVA, estado_alpaca='ACTIVE')

    def test_sobre_plano_y_anidado(self):
        plano = leer_sobre(serializar(crear_sobre('X', {'a': 1})))
        self.assertEqual(plano['datos'], {'a': 1})
        anidado = leer_sobre(b'{"eventId": "%s", "tipo": "X", "datos": {"b": 2}}' % str(uuid.uuid4()).encode())
        self.assertEqual(anidado['datos'], {'b': 2})
        with self.assertRaises(SobreInvalido):
            leer_sobre(b'{"eventId": "%s", "tipo": "X", "datos": 3}' % str(uuid.uuid4()).encode())

    def test_registra_la_orden_una_sola_vez(self):
        sobre = orden_lista(self.usuario, tipo='LIMIT')
        self.assertTrue(registrar_orden_lista(sobre))
        self.assertFalse(registrar_orden_lista(sobre))
        orden = OrdenExterna.objects.get()
        self.assertEqual(orden.estado, OrdenExterna.Estado.POR_ENVIAR)
        self.assertEqual(orden.precio_limite, Decimal('228.5'))
        with self.assertRaises(SobreInvalido):
            registrar_orden_lista(orden_lista(self.usuario, lado='OTRO'))
        with self.assertRaises(SobreInvalido):
            registrar_orden_lista(orden_lista(self.usuario, cantidad='diez'))

    def test_registra_stop_loss_y_take_profit(self):
        registrar_orden_lista(orden_lista(self.usuario, tipo='STOP_LOSS'))
        registrar_orden_lista(orden_lista(self.usuario, tipo='TAKE_PROFIT'))
        sl = OrdenExterna.objects.get(tipo_orden='STOP_LOSS')
        tp = OrdenExterna.objects.get(tipo_orden='TAKE_PROFIT')
        self.assertEqual((sl.precio_stop, sl.precio_limite), (Decimal('210.25'), None))
        self.assertEqual((tp.precio_limite, tp.precio_stop), (Decimal('250'), None))

    def test_rechaza_condicionales_mal_armadas(self):
        casos = [
            orden_lista(self.usuario, tipo='STOP_LOSS', lado='COMPRA'),
            orden_lista(self.usuario, tipo='TAKE_PROFIT', lado='COMPRA'),
            orden_lista(self.usuario, tipo='STOP_LOSS', precioStop=None),
            orden_lista(self.usuario, tipo='STOP_LOSS', precioLimite='250'),
            orden_lista(self.usuario, tipo='TAKE_PROFIT', precioLimite=None),
            orden_lista(self.usuario, tipo='TAKE_PROFIT', precioStop='200'),
            orden_lista(self.usuario, tipo='TRAILING_STOP'),
        ]
        for sobre in casos:
            with self.subTest(tipo=sobre['datos']['tipoOrden']), self.assertRaises(SobreInvalido):
                registrar_orden_lista(sobre)
        self.assertEqual(OrdenExterna.objects.count(), 0)

    def test_condicionales_llegan_al_broker_y_su_ejecucion_se_publica(self):
        for tipo in ('STOP_LOSS', 'TAKE_PROFIT'):
            with self.subTest(tipo=tipo):
                OrdenExterna.objects.all().delete()
                EventoOutbox.objects.all().delete()
                registrar_orden_lista(orden_lista(self.usuario, cantidad='4', tipo=tipo))
                broker = BrokerOrdenesFalso(precio='209.80')
                procesar_envios(broker)
                self.assertEqual(broker.enviadas[0]['tipoOrden'], tipo)
                seguir_ordenes(broker)
                ejecutada = eventos('OrdenEjecutada')
                self.assertEqual((len(ejecutada), ejecutada[0]['tipoOrden']), (1, tipo))
                self.assertEqual(OrdenExterna.objects.get().estado, OrdenExterna.Estado.EJECUTADA)

    def test_el_consumidor_enruta_orden_lista_y_fondos(self):
        canal = mock.Mock()
        procesar_mensaje(canal, mock.Mock(delivery_tag=1), None, serializar(crear_sobre('OrdenLista', {
            'ordenId': str(uuid.uuid4()), 'usuarioId': str(self.usuario), 'ticker': 'AAPL', 'lado': 'VENTA',
            'tipoOrden': 'MARKET', 'cantidad': '1'})))
        procesar_mensaje(canal, mock.Mock(delivery_tag=2), None, serializar(crear_sobre('FondosDepositados', {
            'movimientoId': str(uuid.uuid4()), 'usuarioId': str(self.usuario), 'monto': '500.00'})))
        self.assertEqual(OrdenExterna.objects.count(), 1)
        self.assertEqual(Transferencia.objects.count(), 1)
        self.assertEqual(canal.basic_ack.call_count, 2)

    def test_envia_y_publica_la_ejecucion_parcial_y_la_total(self):
        registrar_orden_lista(orden_lista(self.usuario))
        broker = BrokerOrdenesFalso(parcial=True, precio='200.00')

        self.assertEqual(procesar_envios(broker), 1)
        orden = OrdenExterna.objects.get()
        self.assertEqual(orden.estado, OrdenExterna.Estado.ENVIADA)

        seguir_ordenes(broker)
        parcial = eventos('OrdenEjecucionParcial')
        self.assertEqual(len(parcial), 1)
        self.assertEqual(parcial[0]['cantidadEjecutada'], '5')
        self.assertEqual(parcial[0]['cantidadPendiente'], '5')
        self.assertEqual(parcial[0]['precioEjecucion'], '200')
        self.assertNotIn('datos', parcial[0])

        broker.precio = Decimal('202.00')  # el promedio sube: la segunda porción salió a 204
        seguir_ordenes(broker)
        total = eventos('OrdenEjecutada')
        self.assertEqual(len(total), 1)
        self.assertEqual(total[0]['cantidadEjecutada'], '5')
        self.assertEqual(total[0]['precioEjecucion'], '204')
        self.assertEqual(total[0]['cantidadAcumulada'], '10')
        self.assertEqual(total[0]['cantidadPendiente'], '0')
        self.assertEqual(OrdenExterna.objects.get().estado, OrdenExterna.Estado.EJECUTADA)
        # Ya no está abierta: no se vuelve a consultar.
        self.assertEqual(seguir_ordenes(broker), 0)

    def test_la_ejecucion_conserva_el_comisionista_que_firmo(self):
        comisionista = uuid.uuid4()
        registrar_orden_lista(orden_lista(self.usuario, comisionistaId=str(comisionista)))
        self.assertEqual(OrdenExterna.objects.get().comisionista_id, comisionista)
        broker = BrokerOrdenesFalso(precio='200.00')
        procesar_envios(broker)
        seguir_ordenes(broker)
        self.assertEqual(eventos('OrdenEjecutada')[0]['comisionistaId'], str(comisionista))
        with self.assertRaises(SobreInvalido):
            registrar_orden_lista(orden_lista(self.usuario, comisionistaId='no-es-uuid'))

    def test_rechazo_del_broker(self):
        registrar_orden_lista(orden_lista(self.usuario))
        procesar_envios(BrokerOrdenesFalso(modo_orden='rechazo'))
        rechazo = eventos('OrdenRechazada')[0]
        self.assertEqual((rechazo['origen'], rechazo['motivo']), ('BROKER', 'insufficient buying power'))
        self.assertEqual(OrdenExterna.objects.get().estado, OrdenExterna.Estado.RECHAZADA)

    @override_settings(ORDENES_INTENTOS_MAXIMOS=2)
    def test_falla_temporal_se_reintenta_y_luego_es_fallida(self):
        registrar_orden_lista(orden_lista(self.usuario))
        broker = BrokerOrdenesFalso(modo_orden='5xx')
        procesar_envios(broker)
        self.assertEqual(OrdenExterna.objects.get().intentos, 1)
        OrdenExterna.objects.update(proximo_intento_en=timezone.now() - timedelta(seconds=1))
        procesar_envios(broker)
        self.assertEqual(OrdenExterna.objects.get().estado, OrdenExterna.Estado.FALLIDA)
        self.assertEqual(eventos('OrdenRechazada')[0]['origen'], 'ENVIO')

    def test_sin_cuenta_la_crea_y_espera(self):
        otro = uuid.uuid4()
        registrar_orden_lista(orden_lista(otro))
        procesar_envios(BrokerOrdenesFalso())
        self.assertEqual(OrdenExterna.objects.get(usuario_id=otro).estado, OrdenExterna.Estado.POR_ENVIAR)
        self.assertEqual(CuentaBroker.objects.get(usuario_id=otro).estado, CuentaBroker.Estado.PENDIENTE)

    def test_espera_a_que_el_broker_active_la_cuenta(self):
        broker = BrokerOrdenesFalso()
        broker.estado_de_cuentas = 'SUBMITTED'
        CuentaBroker.objects.filter(usuario_id=self.usuario).update(estado_alpaca='SUBMITTED')
        registrar_orden_lista(orden_lista(self.usuario))
        procesar_envios(broker)
        orden = OrdenExterna.objects.get()
        self.assertEqual((orden.estado, orden.intentos), (OrdenExterna.Estado.POR_ENVIAR, 0))
        self.assertIn('SUBMITTED', orden.ultimo_error)

        broker.estado_de_cuentas = 'ACTIVE'
        OrdenExterna.objects.update(proximo_intento_en=timezone.now() - timedelta(seconds=1))
        procesar_envios(broker)
        self.assertEqual(OrdenExterna.objects.get().estado, OrdenExterna.Estado.ENVIADA)
        self.assertEqual(CuentaBroker.objects.get(usuario_id=self.usuario).estado_alpaca, 'ACTIVE')

    @override_settings(ORDENES_ESPERA_CUENTA_SEGUNDOS=0)
    def test_si_la_cuenta_no_queda_lista_a_tiempo_falla(self):
        registrar_orden_lista(orden_lista(uuid.uuid4()))
        procesar_envios(BrokerOrdenesFalso())
        self.assertEqual(OrdenExterna.objects.get().estado, OrdenExterna.Estado.FALLIDA)

    def test_cuenta_rechazada_falla(self):
        rechazado = uuid.uuid4()
        CuentaBroker.objects.create(usuario_id=rechazado, estado=CuentaBroker.Estado.RECHAZADA, ultimo_error='x')
        registrar_orden_lista(orden_lista(rechazado))
        procesar_envios(BrokerOrdenesFalso())
        self.assertEqual(OrdenExterna.objects.get().estado, OrdenExterna.Estado.FALLIDA)

    def test_cancelada_en_el_broker_tras_una_parte(self):
        registrar_orden_lista(orden_lista(self.usuario))
        broker = BrokerOrdenesFalso(parcial=True)
        procesar_envios(broker)
        seguir_ordenes(broker)
        broker.cancelar(OrdenExterna.objects.get().alpaca_order_id)
        seguir_ordenes(broker)
        rechazo = eventos('OrdenRechazada')[0]
        self.assertEqual((rechazo['codigo'], rechazo['cantidadEjecutada']), ('canceled', '5'))

    def test_deposito_se_transfiere_cuando_la_cuenta_esta_activa(self):
        sobre = leer_sobre(serializar(crear_sobre('FondosDepositados', {
            'movimientoId': str(uuid.uuid4()), 'usuarioId': str(self.usuario), 'monto': '1000.00'})))
        self.assertTrue(registrar_fondos(sobre))
        self.assertFalse(registrar_fondos(sobre))
        broker = BrokerOrdenesFalso()
        self.assertEqual(procesar_transferencias(broker), 1)
        self.assertEqual(broker.transferencias[0][1:], ('INCOMING', '1000.00'))
        self.assertEqual(Transferencia.objects.get().estado, Transferencia.Estado.ENVIADA)

        retiro = leer_sobre(serializar(crear_sobre('FondosRetirados', {
            'movimientoId': str(uuid.uuid4()), 'usuarioId': str(uuid.uuid4()), 'monto': '5'})))
        registrar_fondos(retiro)
        procesar_transferencias(broker)
        self.assertEqual(Transferencia.objects.get(direccion='OUTGOING').intentos, 1)
        # El retiro de un usuario sin cuenta la deja PENDIENTE para crearla con datos de ms01.
        self.assertEqual(CuentaBroker.objects.get(usuario_id=retiro['usuarioId']).estado, 'PENDIENTE')
        with self.assertRaises(SobreInvalido):
            registrar_fondos(leer_sobre(serializar(crear_sobre('FondosDepositados', {'monto': '-1'}))))

    def test_una_transferencia_sin_cuenta_crea_la_cuenta(self):
        usuario = uuid.uuid4()
        Transferencia.objects.create(movimiento_id=uuid.uuid4(), usuario_id=usuario, direccion='INCOMING',
                                     monto=Decimal('10000'))
        procesar_transferencias(BrokerOrdenesFalso())
        self.assertEqual(CuentaBroker.objects.get(usuario_id=usuario).estado, CuentaBroker.Estado.PENDIENTE)
        self.assertEqual(Transferencia.objects.get().estado, Transferencia.Estado.PENDIENTE)

    @override_settings(BROKER_CUENTAS_BACKEND='falso')
    def test_el_trabajador_hace_una_vuelta_completa(self):
        registrar_orden_lista(orden_lista(self.usuario, cantidad='2'))
        call_command('trabajador', '--una-vez', '--sin-rabbit')
        self.assertEqual(OrdenExterna.objects.get().estado, OrdenExterna.Estado.EJECUTADA)
        self.assertEqual(len(eventos('OrdenEjecutada')), 1)
