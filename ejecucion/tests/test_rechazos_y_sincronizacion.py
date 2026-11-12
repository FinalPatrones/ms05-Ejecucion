"""Rechazos de cuenta con aviso y corrección, y sincronización automática de los montos (12-nov)."""

import uuid
from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from ejecucion.broker.alpaca import alfanumerico_ascii, campos_rechazados, mapear_a_alpaca
from ejecucion.broker.falso import BrokerCuentasFalso, BrokerOrdenesFalso
from ejecucion.identidad.ms01 import traducir
from ejecucion.mensajeria.sobre import crear_sobre, leer_sobre, serializar
from ejecucion.models import CuentaBroker, EventoInbox, EventoOutbox, Transferencia
from ejecucion.servicios.cuentas import DATOS_BROKER_ACTUALIZADOS, procesar_pendientes, reabrir_cuenta
from ejecucion.servicios.fondos import (
    TRANSFERENCIA_RECHAZADA,
    compensar_pendientes,
    procesar_transferencias,
    registrar_fondos,
    seguir_transferencias,
)

from .test_datos_ms01 import RESPUESTA


def sobre(tipo, datos):
    return leer_sobre(serializar(crear_sobre(tipo, datos)))


def vencer(modelo):
    modelo.objects.update(proximo_intento_en=timezone.now() - timedelta(seconds=1))


class DatosParaAlpacaTests(TestCase):
    def test_el_departamento_queda_solo_con_letras_numeros_y_espacios(self):
        self.assertEqual(alfanumerico_ascii('Bogotá D.C.'), 'Bogota D C')
        self.assertEqual(alfanumerico_ascii('Norte de Santander'), 'Norte de Santander')
        self.assertIsNone(alfanumerico_ascii(None))
        datos = traducir({**RESPUESTA, 'contacto': {**RESPUESTA['contacto'], 'direccion': {
            **RESPUESTA['contacto']['direccion'], 'departamento': 'Bogotá D.C.'}}})
        self.assertEqual(mapear_a_alpaca(datos)['contact']['state'], 'Bogota D C')

    def test_no_envia_acuerdos_que_alpaca_no_conoce(self):
        respuesta = {**RESPUESTA, 'acuerdos': RESPUESTA['acuerdos'] + [
            {'acuerdo': 'HABEAS_DATOS', 'version': '2026-11', 'firmadoEn': '2026-11-11T02:00:00Z', 'ip': '1.1.1.1'}]}
        acuerdos = mapear_a_alpaca(traducir(respuesta))['agreements']
        self.assertEqual([a['agreement'] for a in acuerdos], ['customer_agreement'])

    def test_traduce_el_motivo_a_los_campos_del_formulario(self):
        self.assertEqual(campos_rechazados('state must contain only alphanumeric and space ASCII characters'),
                         (['direccion.departamento'], False))
        self.assertEqual(campos_rechazados('invalid agreement: habeas_datos'), ([], True))
        self.assertEqual(campos_rechazados('identity.given_name and contact.street_address are invalid'),
                         (['direccion.linea', 'nombre'], False))
        self.assertEqual(campos_rechazados('country_of_birth is invalid')[0], ['paisNacimiento'])
        self.assertEqual(campos_rechazados('falta el dato obligatorio: documento.numero'),
                         (['numeroDocumento'], False))
        self.assertEqual(campos_rechazados(None), ([], False))


class CorreccionDeCuentaTests(TestCase):
    def setUp(self):
        self.usuario = uuid.uuid4()
        self.cuenta = CuentaBroker.objects.create(
            usuario_id=self.usuario, estado=CuentaBroker.Estado.RECHAZADA, intentos=3,
            ultimo_error='state must contain only alphanumeric and space ASCII characters',
            datos_registro={'correo': 'viejo@ejemplo.com'})

    def evento(self, usuario=None):
        return sobre(DATOS_BROKER_ACTUALIZADOS, {'usuarioId': str(usuario or self.usuario)})

    def test_los_datos_corregidos_reabren_la_cuenta_rechazada(self):
        evento = self.evento()
        self.assertTrue(reabrir_cuenta(evento))
        self.cuenta.refresh_from_db()
        self.assertEqual((self.cuenta.estado, self.cuenta.intentos, self.cuenta.ultimo_error,
                          self.cuenta.datos_registro), (CuentaBroker.Estado.PENDIENTE, 0, '', None))
        # Repetido: no hace nada.
        self.assertFalse(reabrir_cuenta(evento))

    def test_con_datos_nuevos_la_cuenta_se_crea(self):
        reabrir_cuenta(self.evento())
        broker = BrokerCuentasFalso('ok')
        procesar_pendientes(broker, fuente_datos=lambda _u: traducir(RESPUESTA))
        self.cuenta.refresh_from_db()
        self.assertEqual(self.cuenta.estado, CuentaBroker.Estado.ACTIVA)
        self.assertEqual(broker.llamadas[0]['correo'], 'ana@ejemplo.com')

    def test_una_cuenta_activa_no_se_reabre(self):
        CuentaBroker.objects.filter(pk=self.cuenta.pk).update(estado=CuentaBroker.Estado.ACTIVA)
        self.assertTrue(reabrir_cuenta(self.evento()))
        self.cuenta.refresh_from_db()
        self.assertEqual(self.cuenta.estado, CuentaBroker.Estado.ACTIVA)

    def test_un_usuario_sin_cuenta_queda_pendiente(self):
        otro = uuid.uuid4()
        reabrir_cuenta(self.evento(otro))
        self.assertEqual(CuentaBroker.objects.get(usuario_id=otro).estado, CuentaBroker.Estado.PENDIENTE)
        self.assertEqual(EventoInbox.objects.count(), 1)

    def test_un_rechazo_interno_lo_marca_como_interno(self):
        CuentaBroker.objects.all().delete()
        CuentaBroker.objects.create(usuario_id=self.usuario, datos_registro=traducir(RESPUESTA))

        class Rechaza(BrokerCuentasFalso):
            def crear_cuenta(self, datos):
                return super().crear_cuenta(datos).rechazado('invalid agreement: habeas_datos')

        procesar_pendientes(Rechaza('ok'))
        [evento] = EventoOutbox.objects.all()
        self.assertEqual((evento.tipo, evento.payload['estado'], evento.payload['interno']),
                         ('CuentaBrokerCreada', 'REJECTED', True))


class SincronizacionDeMontosTests(TestCase):
    def setUp(self):
        self.usuario = uuid.uuid4()
        CuentaBroker.objects.create(usuario_id=self.usuario, alpaca_account_id=uuid.uuid4(),
                                    estado=CuentaBroker.Estado.ACTIVA, estado_alpaca='ACTIVE')

    def depositar(self, broker, monto='100'):
        registrar_fondos(sobre('FondosDepositados', {
            'movimientoId': str(uuid.uuid4()), 'usuarioId': str(self.usuario), 'monto': monto}))
        procesar_transferencias(broker)
        return Transferencia.objects.get()

    def rechazos(self):
        return [e.payload for e in EventoOutbox.objects.filter(tipo=TRANSFERENCIA_RECHAZADA)]

    def test_la_enviada_se_sigue_hasta_liquidarse(self):
        broker = BrokerOrdenesFalso()
        t = self.depositar(broker)
        self.assertEqual(t.estado, Transferencia.Estado.ENVIADA)
        self.assertEqual(seguir_transferencias(broker), 0)  # aún no toca consultarla
        vencer(Transferencia)
        self.assertEqual(seguir_transferencias(broker), 1)
        t.refresh_from_db()
        self.assertEqual((t.estado, t.estado_alpaca), (Transferencia.Estado.COMPLETADA, 'COMPLETE'))
        self.assertEqual(self.rechazos(), [])

    def test_la_que_alpaca_devuelve_despues_se_compensa(self):
        broker = BrokerOrdenesFalso()
        broker.estado_transferencia = 'RETURNED'
        broker.motivo_transferencia = 'R01 insufficient funds'
        t = self.depositar(broker, '2500')
        vencer(Transferencia)
        seguir_transferencias(broker)
        t.refresh_from_db()
        self.assertEqual((t.estado, t.rechazo_publicado), (Transferencia.Estado.RECHAZADA, True))
        [evento] = self.rechazos()
        self.assertEqual((evento['codigo'], evento['monto'], evento['motivo']), ('RETURNED', '2500.00',
                                                                                  'R01 insufficient funds'))
        self.assertEqual(compensar_pendientes(), 0)

    def test_la_que_sigue_en_curso_se_vuelve_a_consultar(self):
        broker = BrokerOrdenesFalso()
        broker.estado_transferencia = 'QUEUED'
        t = self.depositar(broker)
        vencer(Transferencia)
        seguir_transferencias(broker)
        t.refresh_from_db()
        self.assertEqual((t.estado, t.estado_alpaca, t.intentos), (Transferencia.Estado.ENVIADA, 'QUEUED', 1))
        self.assertGreater(t.proximo_intento_en, timezone.now())

    def test_si_no_se_puede_consultar_espera(self):
        t = self.depositar(BrokerOrdenesFalso())
        vencer(Transferencia)
        seguir_transferencias(BrokerOrdenesFalso(modo_orden='5xx'))
        t.refresh_from_db()
        self.assertEqual((t.estado, t.intentos), (Transferencia.Estado.ENVIADA, 1))

    def test_la_enviada_sin_referencia_no_se_sigue(self):
        Transferencia.objects.create(movimiento_id=uuid.uuid4(), usuario_id=self.usuario, direccion='INCOMING',
                                     monto=Decimal('10'), estado=Transferencia.Estado.ENVIADA)
        seguir_transferencias(BrokerOrdenesFalso())
        self.assertEqual(Transferencia.objects.get().estado_alpaca, 'SIN_REFERENCIA')

    def test_el_trabajador_compensa_solo_los_rechazos_viejos(self):
        viejo = Transferencia.objects.create(movimiento_id=uuid.uuid4(), usuario_id=self.usuario,
                                             direccion='INCOMING', monto=Decimal('1000000'),
                                             estado=Transferencia.Estado.RECHAZADA,
                                             ultimo_error='maximum total daily transfer allowed is $50000')
        self.assertEqual(compensar_pendientes(), 1)
        self.assertEqual(compensar_pendientes(), 0)
        [evento] = self.rechazos()
        self.assertEqual((evento['movimientoId'], evento['codigo']), (str(viejo.movimiento_id), 'RECHAZO_PREVIO'))
