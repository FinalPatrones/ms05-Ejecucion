from django.conf import settings
from django.core.exceptions import ImproperlyConfigured


def obtener_broker():
    backend = settings.BROKER_CUENTAS_BACKEND
    if backend == 'alpaca':
        from .alpaca import AlpacaBrokerCuentas
        return AlpacaBrokerCuentas.desde_settings()
    if backend == 'falso':
        from .falso import BrokerCuentasFalso
        return BrokerCuentasFalso()
    raise ImproperlyConfigured(f"BROKER_CUENTAS_BACKEND desconocido: {backend!r}")
