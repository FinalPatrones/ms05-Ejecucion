"""Broker en memoria: reutiliza la simulación existente de ejecuciones y cancelación."""

from ..broker.falso import BrokerOrdenesFalso
from .adaptador_broker import AdaptadorBroker


class BrokerSimulado(AdaptadorBroker):
    def __init__(self, cliente=None, **opciones):
        super().__init__(cliente if cliente is not None else BrokerOrdenesFalso(**opciones))
        self._enviadas_por_identificador = {}

    def enviar_orden(self, account_id, orden):
        clave = (str(account_id), str(orden['ordenId']))
        if clave in self._enviadas_por_identificador:
            return self._enviadas_por_identificador[clave]
        resultado = super().enviar_orden(account_id, orden)
        if resultado.tipo == 'OK':
            self._enviadas_por_identificador[clave] = resultado
        return resultado

    def diagnosticar(self):
        return True, 0, 'broker simulado'
