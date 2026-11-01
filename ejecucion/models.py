"""Modelos de eventos confiables (S3-03): inbox y outbox.

- EventoInbox: el consumidor anota el ``event_id`` antes de procesarlo. Si el
  evento vuelve a llegar (entrega "al menos una vez" de RabbitMQ), la llave
  primaria choca y el evento se ignora: idempotencia.
- EventoOutbox: plantilla de publicación para los eventos que ms05 publica
  (``OrdenEjecutada``, ``OrdenRechazada``, ``CuentaBrokerCreada``). Se guarda en
  la misma transacción que el cambio y el publicador lo envía a RabbitMQ aparte.
"""
from django.db import models


class EventoInbox(models.Model):
    """Eventos ya procesados por el consumidor (dedup por ``event_id``)."""

    event_id = models.UUIDField(primary_key=True)
    tipo = models.CharField(max_length=100)
    procesado_en = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'inbox'

    def __str__(self):
        return f'{self.tipo}:{self.event_id}'


class EventoOutbox(models.Model):
    """Eventos pendientes de publicar en RabbitMQ (outbox transaccional)."""

    event_id = models.UUIDField(primary_key=True)
    tipo = models.CharField(max_length=100)
    payload = models.JSONField()
    creado_en = models.DateTimeField(auto_now_add=True)
    publicado_en = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'outbox'
        indexes = [
            # Pendientes por publicar, en orden de creación.
            models.Index(
                fields=['creado_en'],
                name='outbox_pendientes_idx',
                condition=models.Q(publicado_en__isnull=True),
            ),
        ]

    def __str__(self):
        return f'{self.tipo}:{self.event_id}'
