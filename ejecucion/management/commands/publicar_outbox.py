"""Publicador del outbox hacia inf02 (S3-03, plantilla Python).

Lee en bucle las filas de ``outbox`` con ``publicado_en`` nulo, las publica en
RabbitMQ y, cuando el broker confirma, las marca como publicadas. Si RabbitMQ
está caído, las filas esperan en la base y se publican al volver.

Usa ``select_for_update(skip_locked=True)`` para que, con varias réplicas, dos
publicadores no tomen la misma fila. El ``event_id`` viaja como ``message_id``,
con entrega persistente y publisher confirms.
"""
import logging
import time

import pika
from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from ejecucion.mensajeria.sobre import serializar
from ejecucion.models import EventoOutbox

log = logging.getLogger(__name__)

LOTE = 100
INTERVALO = 1.0  # segundos


class Command(BaseCommand):
    help = 'Publica los eventos pendientes del outbox en inf02 (RabbitMQ).'

    def handle(self, *args, **_opciones):
        parametros = pika.URLParameters(settings.RABBITMQ_URL)
        parametros.heartbeat = 60
        while True:
            try:
                self._ciclo(parametros)
            except (pika.exceptions.AMQPConnectionError,
                    pika.exceptions.StreamLostError) as exc:
                log.warning('RabbitMQ no disponible (%s); los eventos esperan en el outbox', exc)
                time.sleep(5)

    def _ciclo(self, parametros):
        conexion = pika.BlockingConnection(parametros)
        canal = conexion.channel()
        canal.confirm_delivery()  # publisher confirms
        self.stdout.write('Publicador de outbox activo…')
        try:
            while True:
                publicados = self._publicar_lote(canal)
                if publicados == 0:
                    time.sleep(INTERVALO)
        finally:
            conexion.close()

    def _publicar_lote(self, canal):
        publicados = 0
        with transaction.atomic():
            pendientes = (
                EventoOutbox.objects
                .select_for_update(skip_locked=True)
                .filter(publicado_en__isnull=True)
                .order_by('creado_en')[:LOTE]
            )
            for evento in pendientes:
                canal.basic_publish(
                    exchange=settings.RABBITMQ_EXCHANGE,
                    routing_key=evento.tipo,
                    body=serializar(evento.payload),
                    properties=pika.BasicProperties(
                        message_id=str(evento.event_id),
                        content_type='application/json',
                        delivery_mode=2,  # persistente
                    ),
                    mandatory=True,
                )
                # Solo tras el confirm de RabbitMQ (confirm_delivery lanza si falla).
                evento.publicado_en = timezone.now()
                evento.save(update_fields=['publicado_en'])
                publicados += 1
        return publicados
