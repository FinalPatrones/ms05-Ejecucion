from django.conf import settings
from django.core.exceptions import ImproperlyConfigured


def obtener_broker():
    """Broker de cuentas, órdenes y transferencias según BROKER_CUENTAS_BACKEND."""
    backend = settings.BROKER_CUENTAS_BACKEND
    if backend == 'alpaca':
        from .alpaca import AlpacaBrokerOrdenes
        return AlpacaBrokerOrdenes.desde_settings()
    if backend == 'falso':
        from .falso import BrokerOrdenesFalso
        return BrokerOrdenesFalso()
    raise ImproperlyConfigured(f"BROKER_CUENTAS_BACKEND desconocido: {backend!r}")
