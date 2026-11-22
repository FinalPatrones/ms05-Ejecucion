"""Resultados del puerto: los valores externos se conservan solo como metadatos."""

from dataclasses import dataclass
from typing import Literal

from .estados import EstadoEjecucion, EstadoTransferencia

TipoResultado = Literal['OK', 'REINTENTAR', 'RECHAZADO']


@dataclass(frozen=True)
class ResultadoIdentificacion:
    """Resultado seguro de la actualización; nunca incluye valores personales ni respuestas crudas."""

    tipo: TipoResultado
    motivo: str = ''
    esperar_segundos: int | None = None
    estado_externo: str = ''


@dataclass(frozen=True)
class OrdenEjecucion:
    order_id: str
    estado: EstadoEjecucion
    cantidad_ejecutada: str = '0'
    precio_promedio: str | None = None
    actualizada_en: str | None = None
    estado_externo: str = ''


@dataclass(frozen=True)
class ResultadoEjecucion:
    tipo: TipoResultado
    orden: OrdenEjecucion | None = None
    referencia: str | None = None
    codigo: str | None = None
    motivo: str | None = None
    estado_transferencia: EstadoTransferencia = EstadoTransferencia.DESCONOCIDA
