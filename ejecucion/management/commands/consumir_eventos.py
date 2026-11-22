"""Consumidor de eventos de inf02 con inbox idempotente (S3-03, HU-08).

Consume la cola ``ms05.eventos`` (vhost ``/critico``). Por cada
``UsuarioRegistrado``, dentro de una transacción:

1. ``INSERT`` en la tabla ``inbox``. Si el ``event_id`` ya estaba, el evento ya
   se procesó: ``ack`` y se ignora (entrega "al menos una vez" de RabbitMQ).
2. Registra la cuenta del usuario como ``PENDIENTE``. No llama a Alpaca; de eso
   se encarga ``trabajador_cuentas``, así una caída del broker no bloquea la cola.
3. ``commit``.
4. ``ack`` a RabbitMQ DESPUÉS del commit, nunca antes.

Errores:
- Transitorio (p. ej. la base no responde): ``nack`` con reencolado.
- Permanente (mensaje mal formado): ``nack`` sin reencolar -> va a la DLQ.

La topología (exchange, cola, bindings, DLQ) la crea inf05; aquí se usa en modo
pasivo. El consumidor corre como proceso aparte del servidor web (ver inf04).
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
from ...servicios.cuentas import DATOS_BROKER_ACTUALIZADOS, USUARIO_REGISTRADO, reabrir_cuenta, registrar_usuario
from ...servicios.fondos import FONDOS_DEPOSITADOS, FONDOS_RETIRADOS, registrar_fondos
from ...servicios.identificacion import DATOS_IDENTIFICACION_ACTUALIZADOS, registrar_actualizacion
from ...servicios.ordenes import ORDEN_LISTA, registrar_orden_lista

# Manejador de cada evento que consume ms05 (cola ms05.eventos).
MANEJADORES = {
    USUARIO_REGISTRADO: registrar_usuario,
    DATOS_BROKER_ACTUALIZADOS: reabrir_cuenta,
    DATOS_IDENTIFICACION_ACTUALIZADOS: registrar_actualizacion,
    ORDEN_LISTA: registrar_orden_lista,
    FONDOS_DEPOSITADOS: registrar_fondos,
    FONDOS_RETIRADOS: registrar_fondos,
}

log = logging.getLogger(__name__)

ESPERA_RECONEXION_SEGUNDOS = 5
ESPERA_ERROR_BD_SEGUNDOS = 5


def procesar_mensaje(canal, metodo, _propiedades, cuerpo):
    """Callback de pika. Hace ack solo cuando el cambio ya quedó guardado."""
    close_old_connections()
    try:
        sobre = leer_sobre(cuerpo)
    except SobreInvalido as exc:
        log.error('Mensaje descartado, sobre inválido (va a la DLQ): %s', exc)
        canal.basic_nack(delivery_tag=metodo.delivery_tag, requeue=False)
        return

    manejador = MANEJADORES.get(sobre['tipo'])
    if manejador is None:
        log.info('Evento %s sin manejador (tipo %s); se ignora', sobre['eventId'], sobre['tipo'])
        canal.basic_ack(delivery_tag=metodo.delivery_tag)
        return

    try:
        manejador(sobre)
    except SobreInvalido as exc:
        log.error('Evento %s descartado (va a la DLQ): %s', sobre['eventId'], exc)
        canal.basic_nack(delivery_tag=metodo.delivery_tag, requeue=False)
        return
    except Exception:
        # Fallo de base de datos u otro error temporal: se devuelve a la cola.
        log.exception('Error procesando el evento %s; se reencola', sobre['eventId'])
        time.sleep(ESPERA_ERROR_BD_SEGUNDOS)
        canal.basic_nack(delivery_tag=metodo.delivery_tag, requeue=True)
        return

    # ack DESPUÉS del commit (el commit ocurrió dentro de registrar_usuario).
    canal.basic_ack(delivery_tag=metodo.delivery_tag)


def _detener(signum, frame):
    raise KeyboardInterrupt


class Command(BaseCommand):
    help = 'Consume los eventos de inf02 (cola ms05.eventos) con inbox idempotente.'

    def handle(self, *args, **_opciones):
        signal.signal(signal.SIGTERM, _detener)
        while True:
            conexion = None
            try:
                conexion = rabbit.conectar()
                canal = conexion.channel()
                canal.basic_qos(prefetch_count=settings.RABBITMQ_PREFETCH)
                canal.basic_consume(queue=settings.RABBITMQ_COLA, on_message_callback=procesar_mensaje)
                log.info('Escuchando la cola %s', settings.RABBITMQ_COLA)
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
