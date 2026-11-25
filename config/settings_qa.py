"""Ajustes exclusivos de pruebas locales; nunca usar para desplegar ms05."""

# Se conserva Django y su aplicación; los destinos heredados se sustituyen antes del runner.
# pylint: disable=wildcard-import,unused-wildcard-import
from .settings import *  # noqa: F403

SECRET_KEY = 'qa-local-ficticio-no-utilizar-en-produccion'
DEBUG = False
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': ':memory:',
        'TEST': {'NAME': ':memory:'},
    },
}
ALPACA_BASE_URL = 'http://127.0.0.1:1'
ALPACA_TOKEN_URL = 'http://127.0.0.1:1/v1/oauth2/token'
ALPACA_CLIENT_ID = 'qa-ficticio'
ALPACA_CLIENT_SECRET = 'qa-ficticio'
ALPACA_TIMEOUT_SEGUNDOS = 0.1
BROKER_CUENTAS_BACKEND = 'alpaca'
# Vacío conserva los overrides de las pruebas anteriores; TF fija explícitamente ambos a alpaca.
BROKER_EJECUCION_BACKEND = ''
ORDENES_INTENTOS_MAXIMOS = 5
ORDENES_ESPERA_CUENTA_SEGUNDOS = 900
BACKOFF_TOPE_SEGUNDOS = 3600
MS01_URL = 'http://127.0.0.1:1'
MS01_TIMEOUT_SEGUNDOS = 0.1
RABBITMQ_URL = 'amqp://qa:qa@127.0.0.1:1/%2Fqa'
INTERNAL_TOKEN = 'qa-interno-ficticio'
