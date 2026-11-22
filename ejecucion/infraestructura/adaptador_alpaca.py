"""Adaptador real sobre el transporte OAuth2 e idempotencia ya utilizados en producción."""

from ..broker import alpaca
from .adaptador_broker import AdaptadorBroker


class AdaptadorAlpaca(AdaptadorBroker):
    """Los fallos temporales se reprograman con espera exponencial en el trabajador existente.

    No se agregan reintentos síncronos dentro de la transacción ni se repiten transferencias:
    el trabajador conserva sus contadores, topes y próximo instante persistido.
    """

    def __init__(self, cliente=None):
        super().__init__(cliente if cliente is not None else alpaca.AlpacaBrokerOrdenes.desde_settings())

    @classmethod
    def desde_settings(cls):
        return cls()

    def diagnosticar(self):
        return alpaca.sondear(self.cliente)

    def actualizar_identificacion(self, cuenta_id, campos):
        return self.cliente.actualizar_identificacion(cuenta_id, campos)
