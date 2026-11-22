"""Broker en memoria: reutiliza la simulación existente de ejecuciones y cancelación."""

from ..broker.falso import BrokerOrdenesFalso
from ..dominio.resultados import ResultadoIdentificacion
from .identificacion_alpaca import campos_permitidos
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

    def actualizar_identificacion(self, cuenta_id, campos):
        estado = self.estado_cuenta(cuenta_id)
        if not set(campos).issubset(campos_permitidos(estado)):
            return ResultadoIdentificacion('RECHAZADO', 'Estos campos no se pueden modificar en el estado actual.')
        return ResultadoIdentificacion('OK', estado_externo=estado)
