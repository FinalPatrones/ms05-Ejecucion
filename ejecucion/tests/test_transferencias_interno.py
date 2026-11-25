"""GET /interno/transferencias: estado en el broker de los depósitos y retiros de ms06."""

import uuid
from decimal import Decimal

from django.test import Client, TestCase

from ejecucion.models import Transferencia

URL = '/interno/transferencias'


class EstadoTransferenciasTests(TestCase):
    def setUp(self):
        self.cliente = Client(enforce_csrf_checks=True)
        self.usuario = uuid.uuid4()

    def transferencia(self, direccion=Transferencia.Direccion.ENTRADA, estado=Transferencia.Estado.ENVIADA,
                      estado_alpaca='QUEUED'):
        return Transferencia.objects.create(movimiento_id=uuid.uuid4(), usuario_id=self.usuario,
                                            direccion=direccion, monto=Decimal('100.00'), estado=estado,
                                            estado_alpaca=estado_alpaca)

    def test_devuelve_el_estado_de_los_movimientos_pedidos_sin_token(self):
        deposito = self.transferencia()
        retiro = self.transferencia(Transferencia.Direccion.SALIDA, Transferencia.Estado.COMPLETADA, 'COMPLETE')
        self.transferencia()  # otro movimiento: no se pidió
        r = self.cliente.get(URL, {'movimiento_id': [str(deposito.movimiento_id), str(retiro.movimiento_id)]})
        self.assertEqual(r.status_code, 200)
        datos = {t['movimientoId']: t for t in r.json()['transferencias']}
        self.assertEqual(set(datos), {str(deposito.movimiento_id), str(retiro.movimiento_id)})
        self.assertEqual(datos[str(deposito.movimiento_id)]['operacion'], 'DEPOSITO')
        self.assertEqual(datos[str(deposito.movimiento_id)]['estado'], 'ENVIADA')
        self.assertEqual(datos[str(deposito.movimiento_id)]['estadoBroker'], 'QUEUED')
        self.assertEqual(datos[str(deposito.movimiento_id)]['monto'], '100.00')
        self.assertEqual(datos[str(retiro.movimiento_id)]['operacion'], 'RETIRO')
        self.assertEqual(datos[str(retiro.movimiento_id)]['estado'], 'COMPLETADA')

    def test_lo_que_ms05_aun_no_registro_no_aparece(self):
        r = self.cliente.get(URL, {'movimiento_id': str(uuid.uuid4())})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {'transferencias': []})

    def test_estado_del_broker_vacio_es_null(self):
        t = self.transferencia(estado=Transferencia.Estado.PENDIENTE, estado_alpaca='')
        r = self.cliente.get(URL, {'movimiento_id': str(t.movimiento_id)})
        self.assertIsNone(r.json()['transferencias'][0]['estadoBroker'])

    def test_sin_movimientos_demasiados_o_invalidos_es_400(self):
        self.assertEqual(self.cliente.get(URL).status_code, 400)
        muchos = [str(uuid.uuid4()) for _ in range(51)]
        self.assertEqual(self.cliente.get(URL, {'movimiento_id': muchos}).status_code, 400)
        self.assertEqual(self.cliente.get(URL, {'movimiento_id': 'no-es-uuid'}).status_code, 400)

    def test_solo_acepta_get(self):
        self.assertEqual(self.cliente.post(URL).status_code, 403)  # CSRF antes que el 405
        self.assertEqual(Client().post(URL).status_code, 405)
