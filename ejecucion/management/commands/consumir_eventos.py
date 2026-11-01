"""Consumidor de eventos de inf02 con inbox idempotente (S3-03).

Consume la cola ``ms05.eventos`` (vhost ``/critico``). Por cada mensaje:

1. Abre una transacción y hace ``INSERT`` en la tabla ``inbox``. Si el
   ``event_id`` ya estaba, el evento ya se procesó: ``ack`` y se ignora
   (idempotencia frente a la entrega "al menos una vez" de RabbitMQ).
2. Hace el trabajo (p. ej. crear la cuenta del usuario en el broker).
3. ``commit``.
4. ``ack`` a RabbitMQ DESPUÉS del commit, nunca antes.

Errores:
- Transitorio: ``nack`` con reencolado (requeue=True).
- Permanente (mensaje mal formado): ``nack`` sin reencolar -> va a la DLQ.

La topología (exchange, cola, bindings, DLQ) la crea inf05; aquí se usa en modo
pasivo. El consumidor corre como proceso aparte del servidor web (ver inf04).
"""
import json
import logging
import time

import pika
from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import IntegrityError, transaction

from ejecucion.models import EventoInbox

log = logging.getLogger(__name__)


class EventoMalFormado(Exception):
    """Error permanente: el mensaje no se puede procesar, va a la DLQ."""


class Command(BaseCommand):
    help = 'Consume los eventos de inf02 (cola ms05.eventos) con inbox idempotente.'

    def handle(self, *args, **opciones):
        parametros = pika.URLParameters(settings.RABBITMQ_URL)
        parametros.heartbeat = 60
        parametros.blocked_connection_timeout = 30

        while True:
            try:
                self._consumir(parametros)
            except (pika.exceptions.AMQPConnectionError,
                    pika.exceptions.StreamLostError) as exc:
                log.warning('Conexión con RabbitMQ perdida (%s); reintentando en 5 s', exc)
                time.sleep(5)

    def _consumir(self, parametros):
        conexion = pika.BlockingConnection(parametros)
        canal = conexion.channel()
        canal.basic_qos(prefetch_count=settings.RABBITMQ_PREFETCH)
        canal.basic_consume(
            queue=settings.RABBITMQ_COLA,
            on_message_callback=self._al_recibir,
            auto_ack=False,
        )
        self.stdout.write(f'Consumiendo {settings.RABBITMQ_COLA}…')
        try:
            canal.start_consuming()
        finally:
            conexion.close()

    def _al_recibir(self, canal, metodo, propiedades, cuerpo):
        try:
            self._procesar(propiedades, cuerpo)
        except EventoMalFormado as exc:
            log.error('Evento mal formado, va a la DLQ: %s', exc)
            canal.basic_nack(metodo.delivery_tag, requeue=False)
            return
        except Exception as exc:  # noqa: BLE001 — error transitorio: reencolar
            log.exception('Error transitorio procesando el evento: %s', exc)
            canal.basic_nack(metodo.delivery_tag, requeue=True)
            return
        # ack DESPUÉS del commit (el commit ocurrió dentro de _procesar).
        canal.basic_ack(metodo.delivery_tag)

    def _procesar(self, propiedades, cuerpo):
        event_id = getattr(propiedades, 'message_id', None)
        try:
            datos = json.loads(cuerpo)
        except (ValueError, TypeError) as exc:
            raise EventoMalFormado(f'JSON inválido: {exc}') from exc

        event_id = event_id or datos.get('eventId')
        tipo = datos.get('tipo')
        if not event_id or not tipo:
            raise EventoMalFormado('falta eventId o tipo')

        with transaction.atomic():
            try:
                EventoInbox.objects.create(event_id=event_id, tipo=tipo)
            except IntegrityError:
                # Ya procesado: idempotencia. Se hace ack y se ignora.
                log.info('Evento %s ya procesado; se ignora', event_id)
                return
            self._manejar(tipo, datos)

    def _manejar(self, tipo, datos):
        """Despacha el evento a su manejador. Aquí irá la lógica de negocio.

        Para ``UsuarioRegistrado`` (S3-03), creará la cuenta del usuario en el
        broker (ext01 Alpaca) y guardará el mapeo. De momento solo se registra.
        """
        if tipo == 'UsuarioRegistrado':
            log.info('UsuarioRegistrado recibido: %s', datos.get('eventId'))
            # TODO: crear la cuenta en el broker y publicar CuentaBrokerCreada.
        else:
            log.info('Evento %s sin manejador; se marca como procesado', tipo)
