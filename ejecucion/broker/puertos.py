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


@dataclass(frozen=True)
class OrdenBroker:
    """Estado de una orden en el broker, ya traducido (S4-07).

    ``estado`` es el de Alpaca tal cual (new, accepted, partially_filled, filled,
    canceled, expired, rejected...). ``cantidad_ejecutada`` y ``precio_promedio``
    son acumulados.
    """

    order_id: str
    estado: str
    cantidad_ejecutada: str = '0'
    precio_promedio: str | None = None
    actualizada_en: str | None = None


@dataclass(frozen=True)
class ResultadoOperacion:
    """Resultado de enviar una orden o una transferencia.

    - OK: aceptada (``orden`` o ``referencia`` informados).
    - REINTENTAR: falla temporal (5xx, timeout, 429, cuenta aún sin aprobar).
    - RECHAZADO: el broker no la acepta (saldo, símbolo, datos); no se reintenta.
    """

    tipo: TipoResultado
    orden: OrdenBroker | None = None
    referencia: str | None = None
    codigo: str | None = None
    motivo: str | None = None

    @classmethod
    def ok(cls, orden=None, referencia=None, motivo=None):
        return cls('OK', orden=orden, referencia=referencia, motivo=motivo)

    @classmethod
    def reintentar(cls, motivo):
        return cls('REINTENTAR', motivo=motivo)

    @classmethod
    def rechazado(cls, motivo, codigo=None):
        return cls('RECHAZADO', motivo=motivo, codigo=codigo)


class BrokerOrdenes(Protocol):
    def enviar_orden(self, account_id: str, orden: dict) -> ResultadoOperacion:
        """Envía la orden (``client_order_id`` = ID de ms04). Idempotente."""
        ...

    def cancelar_orden(self, account_id: str, order_id: str) -> ResultadoOperacion:
        """Solicita la cancelación y devuelve el estado real conocido del broker."""
        ...

    def estado_cuenta(self, account_id: str) -> str | None:
        """Estado de la cuenta en el broker (SUBMITTED, APPROVED, ACTIVE…) o None si no se pudo leer."""
        ...

    def transferir(self, account_id: str, direccion: str, monto: str) -> ResultadoOperacion:
        """Depósito (INCOMING) o retiro (OUTGOING) por ACH simulado del sandbox."""
        ...

    def consultar_transferencia(self, account_id: str, transfer_id: str) -> ResultadoOperacion:
        """Estado de una transferencia ya enviada: OK con ``referencia`` = estado de Alpaca
        (QUEUED, PENDING, SENT_TO_CLEARING, APPROVED, COMPLETE, RETURNED, REJECTED, CANCELED),
        REINTENTAR si no se pudo leer. ``motivo`` lleva la razón de un rechazo o devolución."""
        ...
