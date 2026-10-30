"""Conexión con RabbitMQ (inf02, vhost /critico)."""

import pika
from django.conf import settings

from .sobre import serializar

# Eventos que ms05 consume. La routing key es el tipo del evento.
EVENTOS_CONSUMIDOS = ('UsuarioRegistrado',)


def conectar():
    parametros = pika.URLParameters(settings.RABBITMQ_URL)
    parametros.heartbeat = 30
    parametros.blocked_connection_timeout = 60
    return pika.BlockingConnection(parametros)


def declarar_exchange(canal):
    canal.exchange_declare(exchange=settings.RABBITMQ_EXCHANGE, exchange_type='topic', durable=True)


def declarar_cola_ms05(canal):
    declarar_exchange(canal)
    canal.queue_declare(queue=settings.RABBITMQ_COLA_MS05, durable=True)
    for tipo in EVENTOS_CONSUMIDOS:
        canal.queue_bind(queue=settings.RABBITMQ_COLA_MS05, exchange=settings.RABBITMQ_EXCHANGE, routing_key=tipo)


class Publicador:
    """Publica sobres en el exchange con confirmación del broker de mensajes.

    Si RabbitMQ no confirma, basic_publish lanza una excepción y el evento queda
    pendiente en el outbox para el siguiente ciclo.
    """

    def __init__(self):
        self._conexion = conectar()
        self._canal = self._conexion.channel()
        declarar_exchange(self._canal)
        self._canal.confirm_delivery()

    def __call__(self, tipo, sobre, message_id):
        self._canal.basic_publish(
            exchange=settings.RABBITMQ_EXCHANGE,
            routing_key=tipo,
            body=serializar(sobre),
            properties=pika.BasicProperties(
                content_type='application/json',
                delivery_mode=pika.DeliveryMode.Persistent,
                message_id=message_id,
                type=tipo,
            ),
        )

    def cerrar(self):
        if self._conexion.is_open:
            self._conexion.close()
