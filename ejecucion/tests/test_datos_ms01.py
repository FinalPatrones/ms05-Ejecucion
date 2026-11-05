import uuid

import httpx
import respx
from django.test import TestCase, override_settings

from ejecucion.broker.alpaca import mapear_a_alpaca
from ejecucion.broker.falso import BrokerCuentasFalso
from ejecucion.identidad.ms01 import DatosNoDisponibles, obtener_datos_broker, traducir
from ejecucion.models import CuentaBroker
from ejecucion.servicios.cuentas import procesar_pendientes

USUARIO = '0b6e9f1c-1111-4c2a-9d7e-5b8a0c3d2e1f'
RESPUESTA = {
    'usuarioId': USUARIO, 'estado': 'ACTIVO',
    'contacto': {'correo': 'ana@ejemplo.com', 'telefono': '+573001112233',
                 'direccion': {'linea': 'Calle 1 # 2-3', 'ciudad': 'Bogota', 'departamento': 'Cundinamarca',
                               'codigoPostal': '110111', 'pais': 'COL'}},
    'identidad': {'nombre': 'Ana', 'apellido': 'Pérez', 'fechaNacimiento': '1990-01-15', 'tipoDocumento': 'CC',
                  'numeroDocumento': '1029384756', 'paisCiudadania': 'COL', 'paisNacimiento': 'COL',
                  'paisResidenciaFiscal': 'COL', 'origenFondos': ['AHORROS', 'EMPLEO']},
    'declaraciones': {'personaControl': False, 'afiliadoBolsaFinra': False, 'politicamenteExpuesto': True,
                      'familiarExpuesto': False},
    'acuerdos': [{'acuerdo': 'CLIENTE_ALPACA', 'version': '2026-10', 'firmadoEn': '2026-10-27T15:00:00Z',
                  'ip': '190.0.0.1'}],
}


@override_settings(MS01_URL='http://ms01:8080')
class DatosMs01Tests(TestCase):
    def test_traduce_al_cuerpo_de_alpaca(self):
        cuerpo = mapear_a_alpaca(traducir(RESPUESTA))
        self.assertEqual(cuerpo['identity']['tax_id'], '1029384756')
        self.assertEqual(cuerpo['identity']['funding_source'], ['savings', 'employment_income'])
        self.assertEqual(cuerpo['contact']['street_address'], ['Calle 1 # 2-3'])
        self.assertEqual(cuerpo['contact']['state'], 'Cundinamarca')
        self.assertEqual(cuerpo['agreements'][0]['agreement'], 'customer_agreement')
        self.assertTrue(cuerpo['disclosures']['is_politically_exposed'])
        sin_fondos = traducir({**RESPUESTA, 'identidad': {**RESPUESTA['identidad'], 'origenFondos': []}})
        self.assertEqual(sin_fondos['fuenteFondos'], ['employment_income'])

    @respx.mock
    def test_obtiene_y_traduce_errores(self):
        ruta = f'http://ms01:8080/interno/usuarios/{USUARIO}/datos-broker'
        respx.get(ruta).mock(side_effect=[httpx.Response(200, json=RESPUESTA), httpx.Response(404),
                                          httpx.Response(503), httpx.ConnectError('x')])
        self.assertEqual(obtener_datos_broker(USUARIO)['correo'], 'ana@ejemplo.com')
        for _ in range(3):
            with self.assertRaises(DatosNoDisponibles):
                obtener_datos_broker(USUARIO)

    def test_la_cuenta_sin_datos_los_pide_a_ms01_y_se_crea(self):
        CuentaBroker.objects.create(usuario_id=uuid.UUID(USUARIO), datos_registro={'correo': 'ana@ejemplo.com'})
        broker = BrokerCuentasFalso()
        procesar_pendientes(broker, fuente_datos=lambda _u: traducir(RESPUESTA))
        cuenta = CuentaBroker.objects.get()
        self.assertEqual(cuenta.estado, CuentaBroker.Estado.ACTIVA)
        self.assertEqual(broker.llamadas[0]['documento']['numero'], '1029384756')

    def test_si_ms01_no_tiene_los_datos_se_reintenta(self):
        CuentaBroker.objects.create(usuario_id=uuid.uuid4())

        def sin_datos(_usuario):
            raise DatosNoDisponibles('ms01 no tiene los datos')

        procesar_pendientes(BrokerCuentasFalso(), fuente_datos=sin_datos)
        cuenta = CuentaBroker.objects.get()
        self.assertEqual((cuenta.estado, cuenta.intentos), (CuentaBroker.Estado.PENDIENTE, 1))
        self.assertIn('ms01', cuenta.ultimo_error)
