"""Conexión con RabbitMQ (inf02, vhost /critico).

El exchange, la cola y los bindings los crea inf05; aquí se usan en modo pasivo
(no se declaran). La publicación del outbox la hace `publicar_outbox`.
"""

import pika
from django.conf import settings


def conectar():
    parametros = pika.URLParameters(settings.RABBITMQ_URL)
    parametros.heartbeat = 60
    parametros.blocked_connection_timeout = 30
    return pika.BlockingConnection(parametros)
