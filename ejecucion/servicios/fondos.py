"""Depósitos y retiros de ms06 reflejados en la cuenta de Alpaca (S4-02).

ms06 acredita el saldo interno al validar el OTP y publica ``FondosDepositados`` o
``FondosRetirados``. ms05 los anota (inbox) y el trabajador crea la transferencia
ACH en la Broker API (en el sandbox el banco es simulado), para que la cuenta del
usuario tenga poder de compra cuando se envíen sus órdenes.

Si el broker rechaza la transferencia (límite diario, una ACH por día hábil…) o la
cuenta del usuario fue rechazada, la transferencia queda RECHAZADA y se publica
``TransferenciaRechazada`` en el outbox, en la misma transacción: ms06 revierte el
movimiento para que el saldo interno vuelva a cuadrar con Alpaca y ms08 avisa al
usuario. Es la compensación de la saga de fondos.

Sincronización sin intervención (12-nov):

- Una transferencia ENVIADA se sigue en el broker hasta que se liquida (COMPLETADA) o
  Alpaca la devuelve, rechaza o cancela después de aceptarla: entonces también se
  compensa.
- Todo rechazo sin ``TransferenciaRechazada`` publicado (``rechazo_publicado``), incluidos
  los anteriores al 9-nov, lo publica el trabajador en su siguiente vuelta: ya no hace
  falta correr ``compensar_transferencias`` a mano.
"""

import logging
import uuid
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.utils import timezone

from ..broker.fabrica import adaptar_broker
from ..dominio.estados import EstadoTransferencia
from ..mensajeria.sobre import SobreInvalido, crear_sobre, datos_de
from ..models import CuentaBroker, EventoInbox, EventoOutbox, Transferencia
from .cuentas import asegurar_cuenta, calcular_backoff

log = logging.getLogger(__name__)

FONDOS_DEPOSITADOS = 'FondosDepositados'
FONDOS_RETIRADOS = 'FondosRetirados'
TRANSFERENCIA_RECHAZADA = 'TransferenciaRechazada'
CUENTA_RECHAZADA = 'CUENTA_RECHAZADA'
MOTIVO_CUENTA_RECHAZADA = 'la cuenta del usuario en el broker fue rechazada'
# Estados internos de seguimiento; el adaptador conserva el detalle externo.
ESTADOS_LIQUIDADA = (EstadoTransferencia.COMPLETADA,)
ESTADOS_FALLIDA = (EstadoTransferencia.FALLIDA,)
SEGUIMIENTO_SEGUNDOS = 60
# Dirección de Alpaca → operación de ms06.
OPERACION = {Transferencia.Direccion.ENTRADA: 'DEPOSITO', Transferencia.Direccion.SALIDA: 'RETIRO'}


def registrar_fondos(sobre):
    d = datos_de(sobre)
    try:
        movimiento = uuid.UUID(str(d.get('movimientoId')))
        usuario = uuid.UUID(str(d.get('usuarioId')))
        monto = Decimal(str(d.get('monto')))
    except (ValueError, InvalidOperation) as exc:
        raise SobreInvalido('movimientoId, usuarioId o monto inválidos') from exc
    if monto <= 0:
        raise SobreInvalido('monto debe ser positivo')
    direccion = (Transferencia.Direccion.ENTRADA if sobre['tipo'] == FONDOS_DEPOSITADOS
                 else Transferencia.Direccion.SALIDA)
    with transaction.atomic():
        _, nuevo = EventoInbox.objects.get_or_create(event_id=sobre['eventId'], defaults={'tipo': sobre['tipo']})
        if not nuevo:
            return False
        Transferencia.objects.get_or_create(movimiento_id=movimiento, defaults={
            'usuario_id': usuario, 'direccion': direccion, 'monto': monto})
        asegurar_cuenta(usuario)
    log.info('Transferencia %s de USD %s registrada para el usuario %s', direccion, monto, usuario)
    return True


def procesar_transferencias(broker, lote=10):
    ids = list(Transferencia.objects.filter(estado=Transferencia.Estado.PENDIENTE,
                                            proximo_intento_en__lte=timezone.now())
               .order_by('proximo_intento_en').values_list('pk', flat=True)[:lote])
    procesadas = 0
    for pk in ids:
        with transaction.atomic():
            t = (Transferencia.objects.select_for_update(skip_locked=True)
                 .filter(pk=pk, estado=Transferencia.Estado.PENDIENTE).first())
            if t is None:
                continue
            _transferir(t, broker)
            procesadas += 1
    return procesadas


def _transferir(t, broker):
    broker = adaptar_broker(broker)
    # Un depósito anterior a la cuenta (usuario cuyo UsuarioRegistrado se perdió) la crea aquí.
    cuenta = CuentaBroker.objects.filter(usuario_id=t.usuario_id).first() or asegurar_cuenta(t.usuario_id)
    if cuenta.estado == CuentaBroker.Estado.RECHAZADA:
        # Reintentar no sirve: la cuenta no se va a activar con estos datos.
        rechazar(t, MOTIVO_CUENTA_RECHAZADA, CUENTA_RECHAZADA)
        return
    if cuenta.estado != CuentaBroker.Estado.ACTIVA or not cuenta.alpaca_account_id:
        _esperar(t, 'la cuenta del usuario en el broker aún no está activa')
        return
    resultado = broker.transferir(str(cuenta.alpaca_account_id), t.direccion, str(t.monto))
    if resultado.tipo == 'OK':
        t.estado = Transferencia.Estado.ENVIADA
        t.alpaca_transfer_id = resultado.referencia or ''
        t.ultimo_error = ''
        t.intentos = 0
        t.proximo_intento_en = timezone.now() + timedelta(seconds=SEGUIMIENTO_SEGUNDOS)
        t.save()
        log.info('Transferencia %s enviada al broker', t.movimiento_id)
    elif resultado.tipo == 'RECHAZADO':
        rechazar(t, resultado.motivo or 'el broker rechazó la transferencia', resultado.codigo)
    else:
        _esperar(t, resultado.motivo or 'falla temporal del broker')


def rechazar(t, motivo, codigo=None):
    """Deja la transferencia RECHAZADA y publica ``TransferenciaRechazada`` (misma transacción)."""
    t.estado = Transferencia.Estado.RECHAZADA
    t.ultimo_error = (motivo or '')[:500]
    t.rechazo_publicado = True
    t.save()
    _publicar_rechazo(t, motivo, codigo)
    log.error('Transferencia %s rechazada: %s', t.movimiento_id, motivo)


def seguir_transferencias(broker, lote=10):
    """Consulta en el broker las transferencias ENVIADA hasta que se liquidan o fallan."""
    ids = list(Transferencia.objects.filter(estado=Transferencia.Estado.ENVIADA,
                                            proximo_intento_en__lte=timezone.now())
               .order_by('proximo_intento_en').values_list('pk', flat=True)[:lote])
    seguidas = 0
    for pk in ids:
        with transaction.atomic():
            t = (Transferencia.objects.select_for_update(skip_locked=True)
                 .filter(pk=pk, estado=Transferencia.Estado.ENVIADA).first())
            if t is None:
                continue
            _seguir(t, broker)
            seguidas += 1
    return seguidas


def _seguir(t, broker):
    broker = adaptar_broker(broker)
    cuenta = CuentaBroker.objects.filter(usuario_id=t.usuario_id).first()
    if cuenta is None or not cuenta.alpaca_account_id or not t.alpaca_transfer_id:
        # Aceptada sin referencia: no hay qué consultar; se da por liquidada y queda en el log.
        log.warning('Transferencia %s ENVIADA sin referencia del broker; no se sigue', t.movimiento_id)
        t.estado = Transferencia.Estado.COMPLETADA
        t.estado_alpaca = 'SIN_REFERENCIA'
        t.save()
        return
    resultado = broker.consultar_transferencia(str(cuenta.alpaca_account_id), t.alpaca_transfer_id)
    if resultado.tipo != 'OK':
        _esperar(t, resultado.motivo or 'no se pudo consultar la transferencia')
        return
    estado = resultado.referencia or ''
    t.estado_alpaca = estado[:30]
    if resultado.estado_transferencia in ESTADOS_LIQUIDADA:
        t.estado = Transferencia.Estado.COMPLETADA
        t.ultimo_error = ''
        t.save()
        log.info('Transferencia %s liquidada en el broker', t.movimiento_id)
    elif resultado.estado_transferencia in ESTADOS_FALLIDA:
        motivo = resultado.motivo or f'el broker marcó la transferencia como {estado}'
        rechazar(t, motivo, estado)
    else:
        t.intentos += 1
        t.proximo_intento_en = timezone.now() + timedelta(seconds=SEGUIMIENTO_SEGUNDOS)
        t.save()


def compensar_pendientes(_broker=None):
    """Tarea del trabajador: publica la compensación de todo rechazo que aún no la tenga."""
    return publicar_rechazos_pendientes()


def _publicar_rechazo(t, motivo, codigo):
    sobre = crear_sobre(TRANSFERENCIA_RECHAZADA, {
        'movimientoId': str(t.movimiento_id),
        'usuarioId': str(t.usuario_id),
        'operacion': OPERACION[t.direccion],
        'monto': format(Decimal(t.monto), 'f'),
        'moneda': 'USD',
        'codigo': codigo,
        'motivo': (motivo or '')[:500],
    })
    EventoOutbox.objects.create(event_id=sobre['eventId'], tipo=TRANSFERENCIA_RECHAZADA, payload=sobre)


def rechazos_sin_publicar():
    """Transferencias RECHAZADA sin ``TransferenciaRechazada`` publicado (anteriores a la compensación)."""
    return list(Transferencia.objects.filter(estado=Transferencia.Estado.RECHAZADA, rechazo_publicado=False)
                .order_by('creado_en'))


def publicar_rechazos_pendientes():
    """Publica la compensación de los rechazos viejos. Idempotente: cada movimiento una sola vez."""
    publicados = 0
    for pendiente in rechazos_sin_publicar():
        with transaction.atomic():
            t = (Transferencia.objects.select_for_update(skip_locked=True)
                 .filter(pk=pendiente.pk, rechazo_publicado=False).first())
            if t is None:
                continue
            _publicar_rechazo(t, t.ultimo_error, 'RECHAZO_PREVIO')
            t.rechazo_publicado = True
            t.save(update_fields=['rechazo_publicado', 'actualizado_en'])
        log.warning('Compensación publicada para el rechazo previo %s (USD %s)', t.movimiento_id, t.monto)
        publicados += 1
    return publicados


def _esperar(t, motivo):
    t.intentos += 1
    t.ultimo_error = motivo[:500]
    t.proximo_intento_en = timezone.now() + timedelta(seconds=calcular_backoff(t.intentos, tope=600))
    t.save()
