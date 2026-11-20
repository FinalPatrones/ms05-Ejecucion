from decimal import Decimal

from .constructor_solicitud import ConstructorSolicitud, TipoOrdenNoSoportada


class ConstructorLimit(ConstructorSolicitud):
    tipo_externo = 'limit'

    def validar(self, orden):
        if not orden.get('precioLimite') or Decimal(str(orden['precioLimite'])) <= 0:
            raise TipoOrdenNoSoportada(f"{orden.get('tipoOrden')} requiere precioLimite")

    def campos(self, orden):
        return {'limit_price': str(orden['precioLimite'])}
