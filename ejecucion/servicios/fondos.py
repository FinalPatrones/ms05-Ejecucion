"""Depósitos y retiros de ms06 reflejados en la cuenta de Alpaca (S4-02).

ms06 acredita el saldo interno al validar el OTP y publica ``FondosDepositados`` o
``FondosRetirados``. ms05 los anota (inbox) y el trabajador crea la transferencia
ACH en la Broker API (en el sandbox el banco es simulado), para que la cuenta del
usuario tenga poder de compra cuando se envíen sus órdenes.
"""

import logging
import uuid
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.utils import timezone

from ..mensajeria.sobre import SobreInvalido, datos_de
from ..models import CuentaBroker, EventoInbox, Transferencia
from .cuentas import asegurar_cuenta, calcular_backoff

log = logging.getLogger(__name__)

FONDOS_DEPOSITADOS = 'FondosDepositados'
FONDOS_RETIRADOS = 'FondosRetirados'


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
    # Un depósito anterior a la cuenta (usuario cuyo UsuarioRegistrado se perdió) la crea aquí.
    cuenta = CuentaBroker.objects.filter(usuario_id=t.usuario_id).first() or asegurar_cuenta(t.usuario_id)
    if cuenta.estado != CuentaBroker.Estado.ACTIVA or not cuenta.alpaca_account_id:
        resultado_motivo = 'la cuenta del usuario en el broker aún no está activa'
        _esperar(t, resultado_motivo)
        return
    resultado = broker.transferir(str(cuenta.alpaca_account_id), t.direccion, str(t.monto))
    if resultado.tipo == 'OK':
        t.estado = Transferencia.Estado.ENVIADA
        t.alpaca_transfer_id = resultado.referencia or ''
        t.ultimo_error = ''
        t.save()
        log.info('Transferencia %s enviada al broker', t.movimiento_id)
    elif resultado.tipo == 'RECHAZADO':
        t.estado = Transferencia.Estado.RECHAZADA
        t.ultimo_error = (resultado.motivo or '')[:500]
        t.save()
        log.error('El broker rechazó la transferencia %s: %s', t.movimiento_id, resultado.motivo)
    else:
        _esperar(t, resultado.motivo or 'falla temporal del broker')


def _esperar(t, motivo):
    t.intentos += 1
    t.ultimo_error = motivo[:500]
    t.proximo_intento_en = timezone.now() + timedelta(seconds=calcular_backoff(t.intentos, tope=600))
    t.save()
