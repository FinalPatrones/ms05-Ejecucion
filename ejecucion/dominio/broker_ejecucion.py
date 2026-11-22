"""Puerto de ejecución; no importa clientes, modelos ni estados de un proveedor."""

from abc import ABC, abstractmethod

from .resultados import ResultadoEjecucion, ResultadoIdentificacion


class BrokerEjecucion(ABC):
    @abstractmethod
    def enviar_orden(self, account_id: str, orden: dict) -> ResultadoEjecucion:
        """Envía una orden con el identificador interno como clave idempotente."""

    @abstractmethod
    def cancelar_orden(self, account_id: str, order_id: str) -> ResultadoEjecucion:
        """Solicita la cancelación y devuelve el estado interno conocido."""

    @abstractmethod
    def consultar_estado(self, account_id: str, order_id: str) -> ResultadoEjecucion:
        """Consulta los acumulados de ejecución y el estado interno de la orden."""

    @abstractmethod
    def crear_cuenta(self, datos: dict):
        """Crea o recupera la cuenta conservando el resultado de creación existente."""

    @abstractmethod
    def cuenta_activa(self, estado_externo: str) -> bool:
        """Indica si los metadatos de una cuenta permiten operar."""

    @abstractmethod
    def estado_cuenta(self, account_id: str) -> str | None:
        """Consulta los metadatos de la cuenta para conservar su contrato público."""

    @abstractmethod
    def transferir(self, account_id: str, direccion: str, monto: str) -> ResultadoEjecucion:
        """Envía una transferencia con el contrato existente."""

    @abstractmethod
    def consultar_transferencia(self, account_id: str, transfer_id: str) -> ResultadoEjecucion:
        """Consulta una transferencia sin exponer sus estados al caso de uso."""

    def espera_reintento(self, intentos: int, tope: int) -> int:
        """Backoff existente; la espera se persiste para no bloquear transacciones con sleep."""
        return min(2 ** min(intentos, 32), tope)

    def actualizar_identificacion(self, cuenta_id: str, campos: dict) -> ResultadoIdentificacion:  # pylint: disable=unused-argument
        """S6-36. Compatibilidad: un adaptador sin soporte rechaza en vez de lanzar un error genérico."""
        return ResultadoIdentificacion('RECHAZADO', 'El adaptador no permite actualizar la identificación.')
