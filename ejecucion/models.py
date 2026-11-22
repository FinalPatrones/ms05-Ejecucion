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


class ActualizacionIdentificacion(models.Model):
    """Trabajo S6-36: solo ids, versión, nombres de campos y resultado; nunca valores personales."""

    class Estado(models.TextChoices):
        PENDIENTE = 'PENDIENTE', 'Pendiente de actualización'
        POR_APERTURA = 'POR_APERTURA', 'Corrección derivada al flujo de apertura'
        SINCRONIZADO = 'SINCRONIZADO', 'Actualización aceptada'
        RECHAZADO = 'RECHAZADO', 'Actualización rechazada'
        OBSOLETA = 'OBSOLETA', 'Existe una versión más reciente'

    evento_id = models.UUIDField(primary_key=True)
    usuario_id = models.UUIDField()
    version_datos = models.PositiveIntegerField()
    origen = models.CharField(max_length=30)
    campos = models.JSONField()
    estado = models.CharField(max_length=20, choices=Estado.choices, default=Estado.PENDIENTE)
    por_apertura = models.BooleanField(default=False)
    intentos = models.PositiveIntegerField(default=0)
    proximo_intento_en = models.DateTimeField(default=timezone.now)
    motivo = models.CharField(max_length=300, blank=True)
    creado_en = models.DateTimeField(auto_now_add=True)
    resuelto_en = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'actualizacion_identificacion'
        constraints = [
            models.UniqueConstraint(fields=['usuario_id', 'version_datos'], name='identificacion_usuario_version'),
            models.CheckConstraint(condition=models.Q(version_datos__gt=0), name='identificacion_version_positiva'),
        ]
        indexes = [models.Index(fields=['estado', 'proximo_intento_en'], name='identificacion_pendientes_idx')]

    def __str__(self):
        return f'ActualizacionIdentificacion({self.usuario_id}, {self.version_datos}, {self.estado})'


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


class OrdenExterna(models.Model):
    """Orden enviada (o por enviar) al broker (S4-07).

    ``orden_id`` es el ID de ms04 y viaja como ``client_order_id`` a Alpaca: un
    reintento del envío no crea otra orden. ``cantidad_ejecutada`` y
    ``valor_ejecutado`` son lo último que se informó, para calcular la porción de
    cada ejecución parcial.
    """

    class Estado(models.TextChoices):
        POR_ENVIAR = 'POR_ENVIAR', 'Recibida de ms04; falta enviarla al broker'
        ENVIADA = 'ENVIADA', 'Aceptada por el broker, sin ejecuciones'
        PARCIAL = 'PARCIAL', 'Ejecutada en parte'
        EJECUTADA = 'EJECUTADA', 'Ejecutada por completo'
        CANCELADA = 'CANCELADA', 'Cancelada en el broker'
        RECHAZADA = 'RECHAZADA', 'Rechazada, cancelada o vencida en el broker'
        FALLIDA = 'FALLIDA', 'No se pudo enviar'

    ABIERTAS = (Estado.ENVIADA, Estado.PARCIAL)

    orden_id = models.UUIDField(unique=True)
    usuario_id = models.UUIDField()
    reserva_id = models.UUIDField(null=True, blank=True)
    # Comisionista que firmó la orden (escenario 6); viaja en OrdenEjecutada para que ms06
    # divida la comisión.
    comisionista_id = models.UUIDField(null=True, blank=True)
    mercado_codigo = models.CharField(max_length=10, blank=True)
    ticker = models.CharField(max_length=12)
    lado = models.CharField(max_length=10)
    tipo_orden = models.CharField(max_length=20)
    cantidad = models.DecimalField(max_digits=18, decimal_places=6)
    precio_limite = models.DecimalField(max_digits=18, decimal_places=4, null=True, blank=True)
    precio_stop = models.DecimalField(max_digits=18, decimal_places=4, null=True, blank=True)
    estado = models.CharField(max_length=12, choices=Estado.choices, default=Estado.POR_ENVIAR)
    alpaca_order_id = models.CharField(max_length=64, blank=True)
    estado_alpaca = models.CharField(max_length=30, blank=True)
    cancelacion_solicitada = models.BooleanField(default=False)
    cantidad_ejecutada = models.DecimalField(max_digits=18, decimal_places=6, default=0)
    valor_ejecutado = models.DecimalField(max_digits=20, decimal_places=6, default=0)
    intentos = models.PositiveIntegerField(default=0)
    proximo_intento_en = models.DateTimeField(default=timezone.now)
    ultimo_error = models.TextField(blank=True)
    creado_en = models.DateTimeField(auto_now_add=True)
    actualizado_en = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'orden_externa'
        indexes = [models.Index(fields=['estado', 'proximo_intento_en'], name='orden_externa_estado_idx')]

    def __str__(self):
        return f'OrdenExterna({self.orden_id}, {self.estado})'


class Transferencia(models.Model):
    """Depósito o retiro registrado en ms06 que se refleja en la cuenta de Alpaca (S4-02)."""

    class Estado(models.TextChoices):
        PENDIENTE = 'PENDIENTE', 'Por enviar al broker'
        ENVIADA = 'ENVIADA', 'Aceptada por el broker; falta que se liquide'
        COMPLETADA = 'COMPLETADA', 'Liquidada en la cuenta del broker'
        RECHAZADA = 'RECHAZADA', 'Rechazada, devuelta o cancelada por el broker'

    class Direccion(models.TextChoices):
        ENTRADA = 'INCOMING', 'Depósito'
        SALIDA = 'OUTGOING', 'Retiro'

    movimiento_id = models.UUIDField(unique=True)
    usuario_id = models.UUIDField()
    direccion = models.CharField(max_length=10, choices=Direccion.choices)
    monto = models.DecimalField(max_digits=18, decimal_places=2)
    estado = models.CharField(max_length=10, choices=Estado.choices, default=Estado.PENDIENTE)
    alpaca_transfer_id = models.CharField(max_length=64, blank=True)
    estado_alpaca = models.CharField(max_length=30, blank=True)
    # True cuando ya se publicó TransferenciaRechazada (la compensación de ms06); el
    # trabajador publica las que falten, así un rechazo nunca queda sin revertir.
    rechazo_publicado = models.BooleanField(default=False)
    intentos = models.PositiveIntegerField(default=0)
    proximo_intento_en = models.DateTimeField(default=timezone.now)
    ultimo_error = models.TextField(blank=True)
    creado_en = models.DateTimeField(auto_now_add=True)
    actualizado_en = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'transferencia'
        indexes = [models.Index(fields=['estado', 'proximo_intento_en'], name='transferencia_estado_idx')]

    def __str__(self):
        return f'Transferencia({self.movimiento_id}, {self.direccion}, {self.estado})'
