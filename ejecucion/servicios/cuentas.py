"""Casos de uso de la creación de cuentas en el broker (HU-08)."""

import logging
import uuid
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from ..mensajeria.sobre import SobreInvalido, crear_sobre
from ..models import CuentaBroker, InboxEvento, OutboxEvento

log = logging.getLogger(__name__)

USUARIO_REGISTRADO = 'UsuarioRegistrado'
CUENTA_BROKER_CREADA = 'CuentaBrokerCreada'


def registrar_usuario(sobre):
    """Registra un UsuarioRegistrado: inbox + cuenta PENDIENTE, en una transacción.

    No llama al broker; así una caída de Alpaca no bloquea la cola.
    Devuelve False si el evento ya se había procesado (duplicado).
    """
    datos = sobre['datos']
    try:
        usuario_id = uuid.UUID(str(datos.get('usuarioId')))
    except ValueError as exc:
        raise SobreInvalido('datos.usuarioId ausente o no es un UUID') from exc

    with transaction.atomic():
        _, nuevo = InboxEvento.objects.get_or_create(event_id=sobre['eventId'], defaults={'tipo': sobre['tipo']})
        if not nuevo:
            log.info('Evento %s duplicado; se ignora', sobre['eventId'])
            return False
        _, creada = CuentaBroker.objects.get_or_create(usuario_id=usuario_id, defaults={'datos_registro': datos})
    if creada:
        log.info('Cuenta del usuario %s registrada como PENDIENTE', usuario_id)
    else:
        log.info('El usuario %s ya tenía cuenta registrada; evento %s sin efecto', usuario_id, sobre['eventId'])
    return True


def calcular_backoff(intentos, tope=None):
    tope = settings.BACKOFF_TOPE_SEGUNDOS if tope is None else tope
    # min() antes de la potencia para no calcular números enormes con muchos intentos.
    return min(2 ** min(intentos, 32), tope)


def procesar_pendientes(broker, lote=10):
    """Intenta crear en el broker las cuentas PENDIENTE cuyo próximo intento ya llegó.

    Cada cuenta se procesa en su propia transacción y con la fila bloqueada, para
    que dos trabajadores no creen la misma cuenta. Devuelve cuántas se procesaron.
    """
    ids = list(
        CuentaBroker.objects
        .filter(estado=CuentaBroker.Estado.PENDIENTE, proximo_intento_en__lte=timezone.now())
        .order_by('proximo_intento_en')
        .values_list('pk', flat=True)[:lote]
    )
    procesadas = 0
    for pk in ids:
        with transaction.atomic():
            cuenta = (
                CuentaBroker.objects.select_for_update(skip_locked=True)
                .filter(pk=pk, estado=CuentaBroker.Estado.PENDIENTE, proximo_intento_en__lte=timezone.now())
                .first()
            )
            if cuenta is None:
                continue  # otro trabajador la tomó o ya cambió
            _procesar_cuenta(cuenta, broker)
            procesadas += 1
    return procesadas


def _procesar_cuenta(cuenta, broker):
    resultado = broker.crear_cuenta(cuenta.datos_registro or {})
    ahora = timezone.now()

    if resultado.tipo == 'OK':
        cuenta.alpaca_account_id = resultado.account_id
        cuenta.estado_alpaca = resultado.estado_broker or ''
        cuenta.estado = CuentaBroker.Estado.ACTIVA
        cuenta.datos_registro = None  # ya no se necesitan; no se guardan datos sensibles de más
        cuenta.ultimo_error = ''
        try:
            with transaction.atomic():
                cuenta.save()
                sobre = crear_sobre(CUENTA_BROKER_CREADA, {
                    'usuarioId': str(cuenta.usuario_id),
                    'alpacaAccountId': str(cuenta.alpaca_account_id),
                    'estadoBroker': cuenta.estado_alpaca,
                })
                OutboxEvento.objects.create(id=sobre['eventId'], tipo=CUENTA_BROKER_CREADA, payload=sobre)
        except IntegrityError:
            # La cuenta del broker ya está asociada a otro usuario (p. ej. mismo correo).
            cuenta.refresh_from_db()
            cuenta.estado = CuentaBroker.Estado.RECHAZADA
            cuenta.ultimo_error = 'la cuenta del broker ya está asociada a otro usuario'
            cuenta.save(update_fields=['estado', 'ultimo_error', 'actualizado_en'])
            log.error('Usuario %s: cuenta del broker duplicada; queda RECHAZADA', cuenta.usuario_id)
            return
        log.info('Usuario %s: cuenta creada en el broker (estado %s)', cuenta.usuario_id, cuenta.estado_alpaca)

    elif resultado.tipo == 'RECHAZADO':
        cuenta.estado = CuentaBroker.Estado.RECHAZADA
        cuenta.ultimo_error = resultado.motivo or 'rechazada por el broker'
        cuenta.save()
        log.warning('Usuario %s: el broker rechazó los datos; queda RECHAZADA', cuenta.usuario_id)

    else:  # REINTENTAR
        cuenta.intentos += 1
        if resultado.esperar_segundos is not None:
            espera = min(resultado.esperar_segundos, settings.BACKOFF_TOPE_SEGUNDOS)
        else:
            espera = calcular_backoff(cuenta.intentos)
        cuenta.proximo_intento_en = ahora + timedelta(seconds=espera)
        cuenta.ultimo_error = resultado.motivo or 'fallo temporal del broker'
        cuenta.save()
        log.warning('Usuario %s: fallo temporal (%s); intento %s, se reintenta en %ss',
                    cuenta.usuario_id, cuenta.ultimo_error, cuenta.intentos, espera)


def publicar_outbox(publicar, lote=50):
    """Publica los eventos pendientes del outbox, en orden de creación.

    `publicar(tipo, sobre, message_id)` debe lanzar una excepción si el broker de
    mensajes no confirma la entrega. Ante un error se deja el evento sin marcar y
    se relanza la excepción (normalmente la conexión se perdió).
    Devuelve cuántos se publicaron.
    """
    pendientes = list(OutboxEvento.objects.filter(publicado_en__isnull=True).order_by('creado_en')[:lote])
    publicados = 0
    for evento in pendientes:
        try:
            publicar(evento.tipo, evento.payload, str(evento.id))
        except Exception:
            OutboxEvento.objects.filter(pk=evento.pk).update(intentos_publicacion=evento.intentos_publicacion + 1)
            log.exception('No se pudo publicar %s %s', evento.tipo, evento.id)
            raise
        OutboxEvento.objects.filter(pk=evento.pk).update(publicado_en=timezone.now())
        publicados += 1
    return publicados
