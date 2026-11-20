"""Entradas compatibles para el consumidor y los trabajadores existentes de ms05."""

# pylint: disable=protected-access
# Fachada de compatibilidad: conserva las entradas auxiliares anteriores.

from ..broker.fabrica import adaptar_broker, normalizar_orden
from .servicio_ejecucion import (
    CANCELACION_BROKER_CONFIRMADA,
    CUATRO_DECIMALES,
    ESTADOS_FINALES_SIN_LLENAR,
    ORDEN_EJECUCION_PARCIAL,
    ORDEN_EJECUTADA,
    ORDEN_LISTA,
    ORDEN_RECHAZADA,
    TIPOS_ORDEN,
    ServicioEjecucion,
)

__all__ = [
    'CANCELACION_BROKER_CONFIRMADA', 'CUATRO_DECIMALES', 'ESTADOS_FINALES_SIN_LLENAR',
    'ORDEN_EJECUCION_PARCIAL', 'ORDEN_EJECUTADA', 'ORDEN_LISTA', 'ORDEN_RECHAZADA', 'TIPOS_ORDEN',
    'procesar_envios', 'registrar_orden_lista', 'seguir_ordenes',
]


def _decimal(valor, campo):
    return ServicioEjecucion()._decimal(valor, campo)


def _uuid(valor, campo, opcional=False):
    return ServicioEjecucion()._uuid(valor, campo, opcional)


def registrar_orden_lista(sobre):
    return ServicioEjecucion().registrar_orden_lista(sobre)


def _datos_comunes(orden):
    return ServicioEjecucion()._datos_comunes(orden)


def _texto(numero):
    return ServicioEjecucion()._texto(numero)


def _publicar(tipo, datos):
    return ServicioEjecucion()._publicar(tipo, datos)


def _rechazar(orden, origen, motivo, codigo=None):
    return ServicioEjecucion()._rechazar(orden, origen, motivo, codigo)


def _cuenta_de(orden):
    return ServicioEjecucion()._cuenta_de(orden)


def procesar_envios(broker, lote=20):
    return ServicioEjecucion(adaptar_broker(broker)).procesar_envios(lote)


def _reintentar(orden, motivo):
    return ServicioEjecucion()._reintentar(orden, motivo)


def _esperar_cuenta(orden, motivo):
    return ServicioEjecucion()._esperar_cuenta(orden, motivo)


def _cuenta_lista(cuenta, broker):
    return ServicioEjecucion(adaptar_broker(broker))._cuenta_lista(cuenta)


def _enviar(orden, broker):
    return ServicioEjecucion(adaptar_broker(broker))._enviar(orden)


def seguir_ordenes(broker, lote=50):
    return ServicioEjecucion(adaptar_broker(broker)).seguir_ordenes(lote)


def _aplicar(orden, estado):
    return ServicioEjecucion()._aplicar(orden, normalizar_orden(estado))
