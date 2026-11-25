"""Integración Docker local de AUD-186: destinos fijos de la red interna de QA."""

# Configuración separada: no cambia los ajustes SQLite ni las guardias de la suite unitaria.
# pylint: disable=wildcard-import,unused-wildcard-import
from .settings_qa import *  # noqa: F403

QA_DOCKER_INTEGRACION = True
ALLOWED_HOSTS = ['127.0.0.1', 'localhost', 'ms05-web']
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': 'ejecucion_qa',
        'USER': 'qa',
        'PASSWORD': 'qa-local',
        'HOST': 'postgres',
        'PORT': '5432',
        'CONN_MAX_AGE': 0,
    },
}
ALPACA_BASE_URL = 'http://alpaca-mock:8765'
ALPACA_TOKEN_URL = 'http://alpaca-mock:8765/v1/oauth2/token'
ALPACA_TIMEOUT_SEGUNDOS = 1.0
BROKER_CUENTAS_BACKEND = 'alpaca'
BROKER_EJECUCION_BACKEND = 'alpaca'
RABBITMQ_URL = 'amqp://qa:qa-local@rabbit:5672/%2Fqa'
RABBITMQ_EXCHANGE = 'acciones.eventos'
RABBITMQ_COLA = 'ms05.eventos'
RABBITMQ_PREFETCH = 10
# No hay ms01 en este entorno; se preparan cuentas ACTIVE antes de publicar órdenes.
MS01_URL = 'http://127.0.0.1:1'
