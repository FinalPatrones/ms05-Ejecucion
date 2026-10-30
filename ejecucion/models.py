import uuid

from django.db import models
from django.utils import timezone


class CuentaBroker(models.Model):
    """Mapeo usuario interno ↔ cuenta en Alpaca y estado de su creación."""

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


class InboxEvento(models.Model):
    """Eventos ya recibidos, para no procesar dos veces el mismo eventId."""

    event_id = models.UUIDField(primary_key=True)
    tipo = models.CharField(max_length=80)
    recibido_en = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'inbox_evento'

    def __str__(self):
        return f'{self.tipo} {self.event_id}'


class OutboxEvento(models.Model):
    """Eventos por publicar, escritos en la misma transacción que el cambio de estado."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4)
    tipo = models.CharField(max_length=80)
    payload = models.JSONField()
    creado_en = models.DateTimeField(auto_now_add=True)
    publicado_en = models.DateTimeField(null=True, blank=True)
    intentos_publicacion = models.PositiveIntegerField(default=0)

    class Meta:
        db_table = 'outbox_evento'
        indexes = [models.Index(fields=['publicado_en', 'creado_en'], name='outbox_pendientes_idx')]

    def __str__(self):
        return f'{self.tipo} {self.id}'
