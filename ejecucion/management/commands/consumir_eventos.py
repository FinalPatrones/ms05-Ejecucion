"""Consume los eventos de ms05 desde RabbitMQ (/critico).

Al recibir UsuarioRegistrado: inbox + cuenta PENDIENTE + commit + ack.
No llama a Alpaca; de eso se encarga `trabajador_cuentas`.
"""

import logging
import signal
import time

import pika.exceptions
from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import close_old_connections

from ...mensajeria import rabbit
from ...mensajeria.sobre import SobreInvalido, leer_sobre
from ...servicios.cuentas import USUARIO_REGISTRADO, registrar_usuario

log = logging.getLogger(__name__)

ESPERA_RECONEXION_SEGUNDOS = 5
ESPERA_ERROR_BD_SEGUNDOS = 5


def procesar_mensaje(canal, metodo, propiedades, cuerpo):
    """Callback de pika. Hace ack solo cuando el cambio ya quedó guardado."""
    close_old_connections()
    try:
        sobre = leer_sobre(cuerpo)
    except SobreInvalido as exc:
        log.error('Mensaje descartado, sobre inválido: %s', exc)
        canal.basic_nack(delivery_tag=metodo.delivery_tag, requeue=False)
        return

    if sobre['tipo'] != USUARIO_REGISTRADO:
        log.info('Evento %s ignorado (tipo %s)', sobre['eventId'], sobre['tipo'])
        canal.basic_ack(delivery_tag=metodo.delivery_tag)
        return

    try:
        registrar_usuario(sobre)
    except SobreInvalido as exc:
        log.error('Evento %s descartado: %s', sobre['eventId'], exc)
        canal.basic_nack(delivery_tag=metodo.delivery_tag, requeue=False)
        return
    except Exception:
        # Fallo de base de datos u otro error temporal: se devuelve a la cola.
        log.exception('Error procesando el evento %s; se reencola', sobre['eventId'])
        time.sleep(ESPERA_ERROR_BD_SEGUNDOS)
        canal.basic_nack(delivery_tag=metodo.delivery_tag, requeue=True)
        return

    canal.basic_ack(delivery_tag=metodo.delivery_tag)


def _detener(signum, frame):
    raise KeyboardInterrupt


class Command(BaseCommand):
    help = 'Consume UsuarioRegistrado de RabbitMQ y registra la cuenta del broker como PENDIENTE.'

    def handle(self, *args, **opciones):
        signal.signal(signal.SIGTERM, _detener)
        while True:
            conexion = None
            try:
                conexion = rabbit.conectar()
                canal = conexion.channel()
                rabbit.declarar_cola_ms05(canal)
                canal.basic_qos(prefetch_count=1)
                canal.basic_consume(queue=settings.RABBITMQ_COLA_MS05, on_message_callback=procesar_mensaje)
                log.info('Escuchando la cola %s', settings.RABBITMQ_COLA_MS05)
                canal.start_consuming()
            except KeyboardInterrupt:
                log.info('Deteniendo el consumidor')
                if conexion and conexion.is_open:
                    conexion.close()
                return
            except pika.exceptions.AMQPError as exc:
                log.warning('Conexión con RabbitMQ perdida (%s); reintento en %ss',
                            type(exc).__name__, ESPERA_RECONEXION_SEGUNDOS)
                time.sleep(ESPERA_RECONEXION_SEGUNDOS)
