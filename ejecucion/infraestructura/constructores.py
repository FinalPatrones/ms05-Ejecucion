"""Registro de constructores de las cuatro órdenes nativas soportadas."""

from .constructor_limit import ConstructorLimit
from .constructor_market import ConstructorMarket
from .constructor_solicitud import TipoOrdenNoSoportada
from .constructor_stop_loss import ConstructorStopLoss
from .constructor_take_profit import ConstructorTakeProfit

CONSTRUCTORES = {
    'MARKET': ConstructorMarket(),
    'LIMIT': ConstructorLimit(),
    'STOP_LOSS': ConstructorStopLoss(),
    'TAKE_PROFIT': ConstructorTakeProfit(),
}


def construir_solicitud(orden):
    tipo = orden.get('tipoOrden')
    try:
        constructor = CONSTRUCTORES[tipo]
    except (KeyError, TypeError) as exc:
        raise TipoOrdenNoSoportada(f'tipo de orden no soportado: {tipo}') from exc
    return constructor.construir(orden)
