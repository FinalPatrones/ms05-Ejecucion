"""S6-36: recepción idempotente, reintentos y respuestas transaccionales."""
import uuid
from datetime import timedelta
from unittest import mock

from django.test import TestCase
from django.utils import timezone

from ejecucion.dominio.resultados import ResultadoIdentificacion
from ejecucion.identidad.ms01 import IdentificacionRechazada, IdentificacionTemporal
from ejecucion.infraestructura.broker_simulado import BrokerSimulado
from ejecucion.mensajeria.sobre import SobreInvalido, crear_sobre
from ejecucion.models import ActualizacionIdentificacion, CuentaBroker, EventoInbox, EventoOutbox
from ejecucion.servicios.identificacion import procesar_actualizaciones, registrar_actualizacion


class IdentificacionTests(TestCase):
    def setUp(self):
        self.usuario = uuid.uuid4()
        self.cuenta = CuentaBroker.objects.create(
            usuario_id=self.usuario, alpaca_account_id=uuid.uuid4(),
            estado=CuentaBroker.Estado.ACTIVA, estado_alpaca='ACTIVE')
        self.sobre = crear_sobre('DatosIdentificacionActualizados', {
            'usuarioId': str(self.usuario), 'versionDatos': 1,
            'origen': 'EDICION_PERFIL', 'campos': ['direccion.ciudad']})
        self.sobre['productor'] = 'ms01'
        self.broker = BrokerSimulado()
        self.estado = mock.patch.object(self.broker, 'estado_cuenta', return_value='ACTIVE')
        self.estado.start()
        self.addCleanup(self.estado.stop)
        self.lectura = mock.patch(
            'ejecucion.servicios.identificacion.obtener_version_identificacion',
            return_value={'direccion.ciudad': 'Bogotá'})
        self.obtener = self.lectura.start()
        self.addCleanup(self.lectura.stop)

    def test_duplicado_produce_una_sola_actualizacion_y_respuesta(self):
        self.assertTrue(registrar_actualizacion(self.sobre))
        self.assertFalse(registrar_actualizacion(self.sobre))
        with mock.patch.object(self.broker, 'actualizar_identificacion',
                               wraps=self.broker.actualizar_identificacion) as actualizar:
            self.assertEqual(procesar_actualizaciones(self.broker), 1)
            self.assertEqual(procesar_actualizaciones(self.broker), 0)
        actualizar.assert_called_once_with(str(self.cuenta.alpaca_account_id), {'direccion.ciudad': 'Bogotá'})
        self.obtener.assert_called_once_with(self.usuario, 1, ['direccion.ciudad'])
        self.assertEqual(EventoInbox.objects.count(), 1)
        trabajo = ActualizacionIdentificacion.objects.get()
        self.assertEqual(trabajo.estado, ActualizacionIdentificacion.Estado.SINCRONIZADO)
        evento = EventoOutbox.objects.get()
        self.assertEqual(evento.tipo, 'CuentaBrokerActualizada')
        self.assertEqual(evento.payload['usuarioId'], str(self.usuario))
        self.assertEqual(evento.payload['versionDatos'], 1)
        self.assertEqual(evento.payload['productor'], 'ms05')
        self.assertNotIn('motivo', evento.payload)
        self.assertNotIn('Bogotá', str(evento.payload))

    def test_rechazo_controlado_no_se_reintenta(self):
        registrar_actualizacion(self.sobre)
        with mock.patch.object(self.broker, 'actualizar_identificacion', return_value=
                               ResultadoIdentificacion('RECHAZADO', 'Alpaca no permite el cambio.')) as actualizar:
            procesar_actualizaciones(self.broker)
            procesar_actualizaciones(self.broker)
        actualizar.assert_called_once()
        trabajo = ActualizacionIdentificacion.objects.get()
        self.assertEqual((trabajo.estado, trabajo.intentos), ('RECHAZADO', 0))
        evento = EventoOutbox.objects.get()
        self.assertEqual(evento.tipo, 'ActualizacionBrokerRechazada')
        self.assertEqual(evento.payload['motivo'], trabajo.motivo)
        self.assertEqual(evento.payload['versionDatos'], 1)

    def test_error_temporal_respeta_espera_y_luego_confirma(self):
        registrar_actualizacion(self.sobre)
        ahora = timezone.now()
        with mock.patch.object(self.broker, 'actualizar_identificacion', return_value=
                               ResultadoIdentificacion('REINTENTAR', esperar_segundos=45)) as actualizar:
            with mock.patch('ejecucion.servicios.identificacion.timezone.now', return_value=ahora):
                procesar_actualizaciones(self.broker)
                self.assertEqual(procesar_actualizaciones(self.broker), 0)
        actualizar.assert_called_once()
        trabajo = ActualizacionIdentificacion.objects.get()
        self.assertEqual(trabajo.intentos, 1)
        self.assertEqual(trabajo.proximo_intento_en, ahora + timedelta(seconds=45))
        self.assertFalse(EventoOutbox.objects.exists())
        ActualizacionIdentificacion.objects.update(proximo_intento_en=ahora)
        procesar_actualizaciones(self.broker)
        self.assertEqual(EventoOutbox.objects.get().tipo, 'CuentaBrokerActualizada')

    def test_fallo_temporal_ms01_reprograma_sin_llamar_al_broker(self):
        registrar_actualizacion(self.sobre)
        self.obtener.side_effect = IdentificacionTemporal('Temporal')
        ahora = timezone.now()
        with mock.patch.object(self.broker, 'actualizar_identificacion') as actualizar:
            with mock.patch('ejecucion.servicios.identificacion.timezone.now', return_value=ahora):
                procesar_actualizaciones(self.broker)
        actualizar.assert_not_called()
        trabajo = ActualizacionIdentificacion.objects.get()
        self.assertEqual(trabajo.proximo_intento_en, ahora + timedelta(seconds=2))
        self.assertFalse(EventoOutbox.objects.exists())

    def test_version_no_disponible_se_rechaza(self):
        registrar_actualizacion(self.sobre)
        self.obtener.side_effect = IdentificacionRechazada('No se encontró la versión.')
        procesar_actualizaciones(self.broker)
        self.assertEqual(EventoOutbox.objects.get().tipo, 'ActualizacionBrokerRechazada')

    def test_resultado_y_outbox_se_revierten_juntos(self):
        registrar_actualizacion(self.sobre)
        with mock.patch('ejecucion.servicios.identificacion.EventoOutbox.objects.create',
                        side_effect=RuntimeError('Fallo de persistencia')):
            with self.assertRaises(RuntimeError):
                procesar_actualizaciones(self.broker)
        trabajo = ActualizacionIdentificacion.objects.get()
        self.assertEqual(trabajo.estado, 'PENDIENTE')
        self.assertIsNone(trabajo.resuelto_en)
        self.assertFalse(EventoOutbox.objects.exists())

    def test_version_anterior_se_descarta_sin_consultar_valores(self):
        registrar_actualizacion(self.sobre)
        nueva = {**self.sobre, 'eventId': str(uuid.uuid4()), 'versionDatos': 2,
                 'origen': 'CORRECCION_RECHAZO'}
        registrar_actualizacion(nueva)
        procesar_actualizaciones(self.broker)
        anterior = ActualizacionIdentificacion.objects.get(version_datos=1)
        self.assertEqual(anterior.estado, 'OBSOLETA')
        self.assertEqual(EventoOutbox.objects.get().payload['versionDatos'], 2)
        self.obtener.assert_called_once_with(self.usuario, 2, ['direccion.ciudad'])

    def test_version_antigua_recibida_tarde_queda_obsoleta(self):
        registrar_actualizacion({**self.sobre, 'versionDatos': 2, 'eventId': str(uuid.uuid4())})
        registrar_actualizacion(self.sobre)
        self.assertEqual(ActualizacionIdentificacion.objects.get(version_datos=1).estado, 'OBSOLETA')

    def test_misma_version_con_otro_evento_no_se_repite(self):
        registrar_actualizacion(self.sobre)
        self.assertFalse(registrar_actualizacion({**self.sobre, 'eventId': str(uuid.uuid4())}))
        with self.assertRaises(SobreInvalido):
            registrar_actualizacion({**self.sobre, 'eventId': str(uuid.uuid4()), 'campos': ['nombre']})
        self.assertEqual(ActualizacionIdentificacion.objects.count(), 1)

    def test_sin_cuenta_espera_apertura_y_publica_su_resultado(self):
        self.cuenta.alpaca_account_id = None
        self.cuenta.save()
        registrar_actualizacion(self.sobre)
        with mock.patch.object(self.broker, 'actualizar_identificacion') as actualizar:
            procesar_actualizaciones(self.broker)
            self.assertFalse(EventoOutbox.objects.exists())
            self.cuenta.refresh_from_db()
            self.cuenta.estado = CuentaBroker.Estado.ACTIVA
            self.cuenta.alpaca_account_id = uuid.uuid4()
            self.cuenta.save()
            ActualizacionIdentificacion.objects.update(proximo_intento_en=timezone.now())
            procesar_actualizaciones(self.broker)
        actualizar.assert_not_called()
        self.obtener.assert_not_called()
        self.assertEqual(EventoOutbox.objects.get().tipo, 'CuentaBrokerActualizada')

    def test_apertura_rechazada_publica_rechazo(self):
        self.cuenta.alpaca_account_id = None
        self.cuenta.save()
        registrar_actualizacion(self.sobre)
        CuentaBroker.objects.filter(pk=self.cuenta.pk).update(estado=CuentaBroker.Estado.RECHAZADA)
        procesar_actualizaciones(self.broker)
        self.assertEqual(EventoOutbox.objects.get().tipo, 'ActualizacionBrokerRechazada')

    def test_sobre_invalido_no_deja_inbox(self):
        casos = [
            {'usuarioId': 'invalido'}, {'eventId': 'invalido'}, {'ocurridoEn': 'ayer'},
            {'productor': 'otro'}, {'version': True}, {'versionDatos': True},
            {'versionDatos': 0}, {'versionDatos': '1'}, {'campos': []},
            {'campos': ['correo']}, {'campos': ['nombre', 'nombre']},
            {'campos': ['nombre', 'apellido']}, {'origen': 'OTRO'}, {'valorPersonal': 'prohibido'},
        ]
        for cambios in casos:
            with self.subTest(cambios=cambios), self.assertRaises(SobreInvalido):
                registrar_actualizacion({**self.sobre, **cambios})
        self.assertFalse(EventoInbox.objects.exists())
