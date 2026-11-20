from .constructor_limit import ConstructorLimit
from .constructor_solicitud import TipoOrdenNoSoportada


class ConstructorTakeProfit(ConstructorLimit):
    vigencia = 'gtc'

    def validar(self, orden):
        if orden.get('lado') != 'VENTA':
            raise TipoOrdenNoSoportada('las órdenes condicionales solo pueden ser de venta')
        super().validar(orden)
