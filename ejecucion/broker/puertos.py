"""Puerto hacia el broker: el dominio depende de esta interfaz, no de Alpaca."""

from dataclasses import dataclass
from typing import Literal, Protocol

TipoResultado = Literal['OK', 'REINTENTAR', 'RECHAZADO']


@dataclass(frozen=True)
class ResultadoCreacion:
    """Resultado de pedir la creación de una cuenta, ya traducido al modelo interno.

    - OK: la cuenta existe en el broker (account_id y estado_broker informados).
    - REINTENTAR: fallo temporal (5xx, timeout, límite de peticiones...).
    - RECHAZADO: el broker no acepta los datos del usuario; no se reintenta.
    """

    tipo: TipoResultado
    account_id: str | None = None
    estado_broker: str | None = None
    motivo: str | None = None
    # Espera pedida por el broker (cabecera Retry-After); manda sobre el backoff.
    esperar_segundos: int | None = None

    @classmethod
    def ok(cls, account_id, estado_broker):
        return cls('OK', account_id=account_id, estado_broker=estado_broker)

    @classmethod
    def reintentar(cls, motivo, esperar_segundos=None):
        return cls('REINTENTAR', motivo=motivo, esperar_segundos=esperar_segundos)

    @classmethod
    def rechazado(cls, motivo):
        return cls('RECHAZADO', motivo=motivo)


class BrokerCuentas(Protocol):
    def crear_cuenta(self, datos: dict) -> ResultadoCreacion:
        """Crea la cuenta del usuario descrito en `datos` (payload de UsuarioRegistrado)."""
        ...
