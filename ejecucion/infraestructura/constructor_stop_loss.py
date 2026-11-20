from decimal import Decimal

from .constructor_solicitud import ConstructorSolicitud, TipoOrdenNoSoportada


class ConstructorStopLoss(ConstructorSolicitud):
    tipo_externo = 'stop'
    vigencia = 'gtc'

    def validar(self, orden):
        if orden.get('lado') != 'VENTA':
            raise TipoOrdenNoSoportada('las órdenes condicionales solo pueden ser de venta')
        if not orden.get('precioStop') or Decimal(str(orden['precioStop'])) <= 0:
            raise TipoOrdenNoSoportada('STOP_LOSS requiere precioStop')

    def campos(self, orden):
        return {'stop_price': str(orden['precioStop'])}
