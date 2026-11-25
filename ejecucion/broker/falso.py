"""Broker simulado para pruebas y desarrollo sin Alpaca."""

import uuid
from decimal import Decimal

from .puertos import OrdenBroker, ResultadoCreacion, ResultadoOperacion

MODOS = ('ok', '5xx', '4xx', '429')


class BrokerCuentasFalso:
    def __init__(self, modo='ok', estado_broker='SUBMITTED', retry_after=30):
        if modo not in MODOS:
            raise ValueError(f'modo debe ser uno de {MODOS}')
        self.modo = modo
        self.estado_broker = estado_broker
        self.retry_after = retry_after
        self.llamadas = []

    def crear_cuenta(self, datos):
        self.llamadas.append(datos)
        if self.modo == 'ok':
            return ResultadoCreacion.ok(str(uuid.uuid4()), self.estado_broker)
        if self.modo == '5xx':
            return ResultadoCreacion.reintentar('el broker respondió 503')
        if self.modo == '429':
            return ResultadoCreacion.reintentar('límite de peticiones del broker (429)', self.retry_after)
        return ResultadoCreacion.rechazado('identity.tax_id no es válido')


class BrokerOrdenesFalso(BrokerCuentasFalso):
    """Broker simulado de órdenes: las llena al consultarlas, en una o dos partes.

    ``modo_orden``: ``ok`` (acepta), ``rechazo`` (422 saldo insuficiente),
    ``5xx`` (falla temporal). ``parcial=True`` llena la mitad en la primera consulta.
    """

    def __init__(self, modo_orden='ok', parcial=False, precio='100.00', **kwargs):
        super().__init__(**kwargs)
        self.modo_orden = modo_orden
        self.parcial = parcial
        self.precio = Decimal(precio)
        self.ordenes = {}
        self.enviadas = []
        self.transferencias = []
        self.estados_transferencia = {}

    def enviar_orden(self, _account_id, orden):
        self.enviadas.append(dict(orden))
        if self.modo_orden == 'rechazo':
            return ResultadoOperacion.rechazado('insufficient buying power', codigo='403')
        if self.modo_orden == '5xx':
            return ResultadoOperacion.reintentar('el broker respondió 503')
        order_id = str(uuid.uuid4())
        self.ordenes[order_id] = {'qty': Decimal(str(orden['cantidad'])), 'llenada': Decimal('0'), 'consultas': 0,
                                  'estado': 'accepted'}
        return ResultadoOperacion.ok(orden=OrdenBroker(order_id, 'accepted'))

    def consultar_orden(self, _account_id, order_id):
        o = self.ordenes[order_id]
        o['consultas'] += 1
        if o['estado'] in ('accepted', 'partially_filled'):
            if self.parcial and o['consultas'] == 1:
                o['llenada'] = (o['qty'] / 2).quantize(Decimal('1'))
                o['estado'] = 'partially_filled'
            else:
                o['llenada'] = o['qty']
                o['estado'] = 'filled'
        precio = str(self.precio) if o['llenada'] > 0 else None
        return ResultadoOperacion.ok(orden=OrdenBroker(order_id, o['estado'], str(o['llenada']), precio,
                                                       '2026-11-05T14:31:02Z'))

    def cancelar(self, order_id):
        """Para las pruebas: la orden se cancela en el broker sin que ms05 lo pida."""
        self.ordenes[order_id]['estado'] = 'canceled'

    def cancelar_orden(self, _account_id, order_id):
        orden = self.ordenes.get(order_id)
        if orden is None:
            return ResultadoOperacion.rechazado('orden no encontrada en el broker', codigo='404')
        if orden['estado'] in ('canceled', 'filled'):
            return ResultadoOperacion.ok(orden=OrdenBroker(order_id, orden['estado'], str(orden['llenada']),
                str(self.precio) if orden['llenada'] else None))
        orden['estado'] = 'canceled'
        return ResultadoOperacion.ok(orden=OrdenBroker(order_id, 'canceled', str(orden['llenada']),
            str(self.precio) if orden['llenada'] else None))

    estado_de_cuentas = 'ACTIVE'

    def estado_cuenta(self, _account_id):
        return self.estado_de_cuentas

    def transferir(self, account_id, direccion, monto):
        self.transferencias.append((account_id, direccion, str(monto)))
        if self.modo_orden == 'rechazo':
            return ResultadoOperacion.rechazado('maximum total daily transfer allowed is $50000', codigo='403')
        if self.modo_orden == '5xx':
            return ResultadoOperacion.reintentar('el broker respondió 503')
        referencia = str(uuid.uuid4())
        self.estados_transferencia[referencia] = self.estado_transferencia
        return ResultadoOperacion.ok(referencia=referencia)

    # Lo que Alpaca deja retirar ya (None: no responde) y cuándo se libera la retención.
    efectivo_retirable = Decimal('1000000')
    libera_en = None

    def retirable(self, _account_id):
        if self.efectivo_retirable is None:
            return None
        return {'cash_withdrawable': self.efectivo_retirable, 'libera_en': self.libera_en}

    # Estado que tendrán las transferencias nuevas al consultarlas (COMPLETE, QUEUED, RETURNED…).
    estado_transferencia = 'COMPLETE'
    motivo_transferencia = None

    def consultar_transferencia(self, _account_id, transfer_id):
        if self.modo_orden == '5xx':
            return ResultadoOperacion.reintentar('el broker respondió 503')
        estado = self.estados_transferencia.get(transfer_id, self.estado_transferencia)
        return ResultadoOperacion.ok(referencia=estado, motivo=self.motivo_transferencia)
