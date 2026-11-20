"""Estados que utiliza la aplicación, independientes del vocabulario del broker."""

from enum import StrEnum


class EstadoEjecucion(StrEnum):
    ENVIADA = 'ENVIADA'
    PARCIAL = 'PARCIAL'
    EJECUTADA = 'EJECUTADA'
    CANCELACION_PENDIENTE = 'CANCELACION_PENDIENTE'
    CANCELADA = 'CANCELADA'
    EXPIRADA = 'EXPIRADA'
    RECHAZADA = 'RECHAZADA'
    FINALIZADA = 'FINALIZADA'
    SUSPENDIDA = 'SUSPENDIDA'
    DESCONOCIDA = 'DESCONOCIDA'


class EstadoTransferencia(StrEnum):
    PENDIENTE = 'PENDIENTE'
    COMPLETADA = 'COMPLETADA'
    FALLIDA = 'FALLIDA'
    DESCONOCIDA = 'DESCONOCIDA'
