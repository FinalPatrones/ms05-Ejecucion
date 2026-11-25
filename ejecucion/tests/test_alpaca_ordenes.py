import json

import httpx
import respx
from django.test import SimpleTestCase

from ejecucion.broker.alpaca import AlpacaBrokerOrdenes, TipoOrdenNoSoportada, cuerpo_orden

BASE = 'https://broker-api.sandbox.alpaca.markets'
TOKEN_URL = 'https://auth.sandbox.alpaca.markets/oauth2/token'
CUENTA = 'b9b19618-22dd-4e80-8432-fc9e1ba0b27d'
ORDEN = {'ordenId': 'c3a1e7d2-2222-4f0b-8c1a-7e6d5c4b3a29', 'ticker': 'AAPL', 'lado': 'COMPRA',
         'tipoOrden': 'LIMIT', 'cantidad': '10', 'precioLimite': '228.5'}
VENTA = {'ordenId': 'd4b2f8e3-3333-4a1c-9d2b-8f7e6d5c4b3a', 'ticker': 'AAPL', 'lado': 'VENTA', 'cantidad': '5'}
RESPUESTA = {'id': 'o-1', 'status': 'partially_filled', 'filled_qty': '4', 'filled_avg_price': '228.41',
             'filled_at': None, 'updated_at': '2026-11-05T14:31:02Z'}


class AlpacaOrdenesTests(SimpleTestCase):
    def setUp(self):
        self.http = respx.mock(assert_all_mocked=True, assert_all_called=False)
        self.http.start()
        self.addCleanup(self.http.stop)
        self.http.post(TOKEN_URL).respond(200, json={'access_token': 't', 'expires_in': 3600})
        self.broker = AlpacaBrokerOrdenes(BASE, TOKEN_URL, 'id', 'secreto')
        self.ruta = f'{BASE}/v1/trading/accounts/{CUENTA}/orders'

    def test_traduce_la_orden(self):
        cuerpo = cuerpo_orden(ORDEN)
        self.assertEqual((cuerpo['side'], cuerpo['type'], cuerpo['limit_price']), ('buy', 'limit', '228.5'))
        self.assertEqual(cuerpo['client_order_id'], ORDEN['ordenId'])
        venta = cuerpo_orden({**ORDEN, 'lado': 'VENTA', 'tipoOrden': 'MARKET'})
        self.assertEqual((venta['side'], venta['type']), ('sell', 'market'))
        self.assertNotIn('limit_price', venta)

    def test_envia_y_lee_el_estado(self):
        ruta = self.http.post(self.ruta).respond(200, json=RESPUESTA)
        r = self.broker.enviar_orden(CUENTA, ORDEN)
        self.assertEqual((r.tipo, r.orden.cantidad_ejecutada, r.orden.precio_promedio), ('OK', '4', '228.41'))
        self.assertEqual(json.loads(ruta.calls.last.request.content)['qty'], '10')

    def test_saldo_insuficiente_es_rechazo(self):
        self.http.post(self.ruta).respond(403, json={'message': 'insufficient buying power'})
        r = self.broker.enviar_orden(CUENTA, ORDEN)
        self.assertEqual((r.tipo, r.motivo, r.codigo), ('RECHAZADO', 'insufficient buying power', '403'))

    def test_duplicado_adopta_la_orden_existente(self):
        self.http.post(self.ruta).respond(422, json={'message': 'client_order_id must be unique'})
        self.http.get(f'{self.ruta}:by_client_order_id').respond(200, json=RESPUESTA)
        self.assertEqual(self.broker.enviar_orden(CUENTA, ORDEN).orden.order_id, 'o-1')

    def test_5xx_y_red_reintentan(self):
        self.http.post(self.ruta).mock(side_effect=[httpx.Response(503), httpx.ConnectError('x')])
        self.assertEqual(self.broker.enviar_orden(CUENTA, ORDEN).tipo, 'REINTENTAR')
        self.assertEqual(self.broker.enviar_orden(CUENTA, ORDEN).tipo, 'REINTENTAR')

    def test_consulta(self):
        self.http.get(f'{self.ruta}/o-1').respond(200, json={**RESPUESTA, 'status': 'filled', 'filled_qty': '10'})
        self.http.get(f'{self.ruta}/o-2').respond(500)
        self.assertEqual(self.broker.consultar_orden(CUENTA, 'o-1').orden.estado, 'filled')
        self.assertEqual(self.broker.consultar_orden(CUENTA, 'o-2').tipo, 'REINTENTAR')

    def test_transferencia_crea_la_relacion_ach_si_falta(self):
        relaciones = f'{BASE}/v1/accounts/{CUENTA}/ach_relationships'
        self.http.get(relaciones).respond(200, json=[])
        crear = self.http.post(relaciones).respond(200, json={'id': 'rel-1'})
        transfer = self.http.post(f'{BASE}/v1/accounts/{CUENTA}/transfers').respond(200, json={'id': 'tr-1'})
        r = self.broker.transferir(CUENTA, 'INCOMING', '500.00')
        self.assertEqual((r.tipo, r.referencia), ('OK', 'tr-1'))
        self.assertTrue(crear.called)
        self.assertEqual(json.loads(transfer.calls.last.request.content)['relationship_id'], 'rel-1')

    def test_stop_loss_es_una_orden_stop(self):
        c = cuerpo_orden({**VENTA, 'tipoOrden': 'STOP_LOSS', 'precioStop': '210.25'})
        self.assertEqual((c['side'], c['type'], c['stop_price']), ('sell', 'stop', '210.25'))
        self.assertNotIn('limit_price', c)

    def test_take_profit_es_una_orden_limit_de_venta(self):
        c = cuerpo_orden({**VENTA, 'tipoOrden': 'TAKE_PROFIT', 'precioLimite': '250'})
        self.assertEqual((c['side'], c['type'], c['limit_price']), ('sell', 'limit', '250'))
        self.assertNotIn('stop_price', c)

    def test_ordenes_mal_armadas_no_se_traducen(self):
        casos = [
            {**VENTA, 'tipoOrden': 'STOP_LOSS'},
            {**VENTA, 'tipoOrden': 'TAKE_PROFIT'},
            {**VENTA, 'lado': 'COMPRA', 'tipoOrden': 'STOP_LOSS', 'precioStop': '200'},
            {**VENTA, 'lado': 'COMPRA', 'tipoOrden': 'TAKE_PROFIT', 'precioLimite': '250'},
            {**VENTA, 'tipoOrden': 'TRAILING_STOP'},
        ]
        for orden in casos:
            with self.subTest(orden=orden), self.assertRaises(TipoOrdenNoSoportada):
                cuerpo_orden(orden)

    def test_orden_mal_armada_se_rechaza_sin_llamar_al_broker(self):
        ruta = self.http.post(self.ruta).respond(200, json=RESPUESTA)
        r = self.broker.enviar_orden(CUENTA, {**VENTA, 'tipoOrden': 'STOP_LOSS'})
        self.assertEqual((r.tipo, r.codigo), ('RECHAZADO', 'TIPO_NO_SOPORTADO'))
        self.assertFalse(ruta.called)

    def test_transferencia_reutiliza_la_relacion_y_traduce_errores(self):
        self.http.get(f'{BASE}/v1/accounts/{CUENTA}/ach_relationships').respond(
            200, json=[{'id': 'rel-1', 'status': 'APPROVED'}])
        self.http.post(f'{BASE}/v1/accounts/{CUENTA}/transfers').mock(
            side_effect=[httpx.Response(422, json={'message': 'monto inválido'}), httpx.Response(503)])
        self.assertEqual(self.broker.transferir(CUENTA, 'OUTGOING', '5').tipo, 'RECHAZADO')
        self.assertEqual(self.broker.transferir(CUENTA, 'OUTGOING', '5').tipo, 'REINTENTAR')


class AlpacaRetirableTests(SimpleTestCase):
    """cash_withdrawable y la retención (hold_until) de los depósitos ACH."""

    def setUp(self):
        self.http = respx.mock(assert_all_mocked=True, assert_all_called=False)
        self.http.start()
        self.addCleanup(self.http.stop)
        self.http.post(TOKEN_URL).respond(200, json={'access_token': 't', 'expires_in': 3600})
        self.broker = AlpacaBrokerOrdenes(BASE, TOKEN_URL, 'id', 'secreto')
        self.cuenta = f'{BASE}/v1/trading/accounts/{CUENTA}/account'
        self.transferencias = f'{BASE}/v1/accounts/{CUENTA}/transfers'

    def test_devuelve_lo_retirable_y_la_retencion_mas_proxima(self):
        self.http.get(self.cuenta).respond(200, json={'cash': '30100.57', 'cash_withdrawable': '0'})
        self.http.get(self.transferencias).respond(200, json=[
            {'status': 'COMPLETE', 'hold_until': '2999-01-05T14:30:00Z'},
            {'status': 'COMPLETE', 'hold_until': '2999-01-02T14:30:00Z'},
            {'status': 'RETURNED', 'hold_until': '2998-01-01T14:30:00Z'},
            {'status': 'COMPLETE', 'hold_until': '2020-01-01T14:30:00Z'},
            {'status': 'COMPLETE', 'hold_until': None},
        ])
        r = self.broker.retirable(CUENTA)
        self.assertEqual(str(r['cash_withdrawable']), '0')
        self.assertEqual(r['libera_en'].isoformat(), '2999-01-02T14:30:00+00:00')

    def test_sin_retenciones_o_sin_lista_no_hay_fecha(self):
        self.http.get(self.cuenta).respond(200, json={'cash_withdrawable': '120.50'})
        self.http.get(self.transferencias).respond(500)
        r = self.broker.retirable(CUENTA)
        self.assertEqual((str(r['cash_withdrawable']), r['libera_en']), ('120.50', None))

    def test_si_alpaca_no_responde_es_none(self):
        self.http.get(self.cuenta).mock(side_effect=[httpx.Response(503), httpx.Response(200, json={
            'cash_withdrawable': 'no-es-numero'})])
        self.assertIsNone(self.broker.retirable(CUENTA))
        self.assertIsNone(self.broker.retirable(CUENTA))
