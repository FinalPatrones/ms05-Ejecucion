"""Composición de adaptadores: las decisiones de proveedor quedan fuera del servicio."""

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

from ..dominio.broker_ejecucion import BrokerEjecucion


def backend_configurado():
    return getattr(settings, 'BROKER_EJECUCION_BACKEND', '') or settings.BROKER_CUENTAS_BACKEND


def _broker_simulado():
    from ..infraestructura.broker_simulado import BrokerSimulado
    return BrokerSimulado()


def obtener_broker():
    """Puerto de cuentas, órdenes y transferencias; mantiene las opciones de settings existentes."""
    backend = backend_configurado()
    if backend in ('alpaca', 'real'):
        from ..infraestructura.adaptador_alpaca import AdaptadorAlpaca
        return AdaptadorAlpaca.desde_settings()
    if backend in ('falso', 'simulado'):
        return _broker_simulado()
    raise ImproperlyConfigured(f"BROKER_CUENTAS_BACKEND desconocido: {backend!r}")


def adaptar_broker(broker):
    """Entrada compatible para clientes anteriores inyectados por los consumidores existentes."""
    if isinstance(broker, BrokerEjecucion):
        return broker
    from ..infraestructura.adaptador_broker import AdaptadorBroker
    return AdaptadorBroker(broker)


def normalizar_orden(orden):
    """Traducción en la frontera de compatibilidad, antes de entrar al caso de uso."""
    from ..infraestructura.traductor_estado_alpaca import TraductorEstadoAlpaca
    return TraductorEstadoAlpaca.orden(orden)


def campos_rechazados(motivo):
    """Conserva la traducción de errores de cuenta sin acoplar el caso de uso al proveedor."""
    from .alpaca import campos_rechazados as traducir_campos
    return traducir_campos(motivo)
