"""Modelos de ms05: cuentas del broker (HU-08) y eventos confiables (S3-03).

- CuentaBroker: mapeo usuario interno ↔ cuenta en Alpaca.
- EventoInbox: el consumidor anota el ``event_id`` antes de procesarlo. Si el
  evento vuelve a llegar (entrega "al menos una vez" de RabbitMQ), la llave
  primaria choca y el evento se ignora: idempotencia.
- EventoOutbox: plantilla de publicación para los eventos que ms05 publica
  (``OrdenEjecutada``, ``OrdenRechazada``, ``CuentaBrokerCreada``). Se guarda en
  la misma transacción que el cambio y el publicador lo envía a RabbitMQ aparte.
"""
from django.db import models
from django.utils import timezone


class CuentaBroker(models.Model):
    """Mapeo usuario interno ↔ cuenta en Alpaca y estado de su creación (HU-08)."""

    class Estado(models.TextChoices):
        PENDIENTE = 'PENDIENTE', 'Pendiente de cuenta en custodio'
        ACTIVA = 'ACTIVA', 'Cuenta creada en el broker'
        RECHAZADA = 'RECHAZADA', 'Datos rechazados por el broker'

    usuario_id = models.UUIDField(unique=True)
    alpaca_account_id = models.UUIDField(null=True, blank=True, unique=True)
    estado = models.CharField(max_length=10, choices=Estado.choices, default=Estado.PENDIENTE)
    # Estado tal cual lo devuelve Alpaca (SUBMITTED, APPROVED, ACTIVE...). No se supone.
    estado_alpaca = models.CharField(max_length=40, blank=True)
    # Datos de identificación del usuario necesarios para Alpaca. Son sensibles:
    # nunca se loguean y se borran cuando la cuenta queda creada.
    datos_registro = models.JSONField(null=True, blank=True)
    intentos = models.PositiveIntegerField(default=0)
    proximo_intento_en = models.DateTimeField(default=timezone.now)
    ultimo_error = models.TextField(blank=True)
    creado_en = models.DateTimeField(auto_now_add=True)
    actualizado_en = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'cuenta_broker'
        indexes = [models.Index(fields=['estado', 'proximo_intento_en'], name='cuenta_pendientes_idx')]

    def __str__(self):
        return f'CuentaBroker(usuario={self.usuario_id}, estado={self.estado})'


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
