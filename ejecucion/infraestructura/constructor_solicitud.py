"""Construcción de solicitudes del proveedor sin seleccionar tipos con if/elif."""

from abc import ABC, abstractmethod


class TipoOrdenNoSoportada(ValueError):
    """La orden no cumple el contrato soportado por el adaptador."""


class ConstructorSolicitud(ABC):
    tipo_externo = ''
    vigencia = 'day'

    def construir(self, orden):
        self.validar(orden)
        cuerpo = {
            'symbol': orden['ticker'], 'qty': str(orden['cantidad']),
            'side': 'buy' if orden.get('lado') == 'COMPRA' else 'sell',
            'type': self.tipo_externo, 'time_in_force': self.vigencia,
            'client_order_id': str(orden['ordenId']),
        }
        cuerpo.update(self.campos(orden))
        return cuerpo

    @abstractmethod
    def validar(self, orden):
        """Conserva las validaciones específicas de cada tipo."""

    @abstractmethod
    def campos(self, orden):
        """Campos adicionales del tipo de orden."""
