"""Adapta los clientes existentes al puerto sin filtrar sus estados al servicio."""

from ..dominio.broker_ejecucion import BrokerEjecucion
from .traductor_estado_alpaca import TraductorEstadoAlpaca


class AdaptadorBroker(BrokerEjecucion):
    def __init__(self, cliente):
        self.cliente = cliente

    def enviar_orden(self, account_id, orden):
        return TraductorEstadoAlpaca.resultado(self.cliente.enviar_orden(account_id, orden))

    def cancelar_orden(self, account_id, order_id):
        return TraductorEstadoAlpaca.resultado(self.cliente.cancelar_orden(account_id, order_id))

    def consultar_estado(self, account_id, order_id):
        return TraductorEstadoAlpaca.resultado(self.cliente.consultar_orden(account_id, order_id))

    def consultar_orden(self, account_id, order_id):
        """Alias para los consumidores del puerto anterior."""
        return self.consultar_estado(account_id, order_id)

    def crear_cuenta(self, datos):
        return self.cliente.crear_cuenta(datos)

    def cuenta_activa(self, estado_externo):
        return TraductorEstadoAlpaca.cuenta_activa(estado_externo)

    def estado_cuenta(self, account_id):
        return self.cliente.estado_cuenta(account_id)

    def transferir(self, account_id, direccion, monto):
        return TraductorEstadoAlpaca.resultado(self.cliente.transferir(account_id, direccion, monto))

    def consultar_transferencia(self, account_id, transfer_id):
        return TraductorEstadoAlpaca.resultado(self.cliente.consultar_transferencia(account_id, transfer_id))
