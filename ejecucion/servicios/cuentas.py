"""Casos de uso de la creación de cuentas en el broker (HU-08)."""

import logging
import uuid
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from ..broker.fabrica import campos_rechazados
from ..broker.puertos import ResultadoCreacion
from ..identidad.ms01 import DatosNoDisponibles, obtener_datos_broker
from ..mensajeria.sobre import SobreInvalido, crear_sobre, datos_de
from ..models import CuentaBroker, EventoInbox, EventoOutbox

log = logging.getLogger(__name__)

USUARIO_REGISTRADO = 'UsuarioRegistrado'
CUENTA_BROKER_CREADA = 'CuentaBrokerCreada'
DATOS_BROKER_ACTUALIZADOS = 'DatosBrokerActualizados'
ESTADO_RECHAZADA = 'REJECTED'


def registrar_usuario(sobre):
    """Registra un UsuarioRegistrado: inbox + cuenta PENDIENTE, en una transacción.

    No llama al broker; así una caída de Alpaca no bloquea la cola.
    Devuelve False si el evento ya se había procesado (duplicado).
    """
    datos = datos_de(sobre)
    try:
        usuario_id = uuid.UUID(str(datos.get('usuarioId')))
    except ValueError as exc:
        raise SobreInvalido('datos.usuarioId ausente o no es un UUID') from exc

    with transaction.atomic():
        _, nuevo = EventoInbox.objects.get_or_create(event_id=sobre['eventId'], defaults={'tipo': sobre['tipo']})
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


def procesar_pendientes(broker, lote=10, fuente_datos=None):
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
            _procesar_cuenta(cuenta, broker, fuente_datos or obtener_datos_broker)
            procesadas += 1
    return procesadas


def _datos_completos(datos):
    return bool(datos and datos.get('documento') and datos.get('direccion') and datos.get('acuerdos'))


def _procesar_cuenta(cuenta, broker, fuente_datos):
    datos = cuenta.datos_registro or {}
    if not _datos_completos(datos):
        # UsuarioRegistrado no trae identidad ni dirección: se piden a ms01.
        try:
            datos = fuente_datos(cuenta.usuario_id)
        except DatosNoDisponibles as exc:
            resultado = ResultadoCreacion.reintentar(str(exc))
        else:
            cuenta.datos_registro = datos
            resultado = broker.crear_cuenta(datos)
    else:
        resultado = broker.crear_cuenta(datos)
    _aplicar_resultado(cuenta, resultado)


def asegurar_cuenta(usuario_id):
    """La cuenta del usuario; si no existe (su UsuarioRegistrado se perdió), la crea PENDIENTE."""
    cuenta, creada = CuentaBroker.objects.get_or_create(usuario_id=usuario_id)
    if creada:
        log.info('Usuario %s sin cuenta registrada: se crea PENDIENTE con datos de ms01', usuario_id)
    return cuenta


def _aplicar_resultado(cuenta, resultado):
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
                # Campos de E15 (contratos de eventos): ms01 lee cuentaExternaId y estado.
                sobre = crear_sobre(CUENTA_BROKER_CREADA, {
                    'usuarioId': str(cuenta.usuario_id),
                    'cuentaExternaId': str(cuenta.alpaca_account_id),
                    'estado': cuenta.estado_alpaca or 'SUBMITTED',
                    'motivo': None,
                })
                EventoOutbox.objects.create(event_id=sobre['eventId'], tipo=CUENTA_BROKER_CREADA, payload=sobre)
        except IntegrityError:
            # La cuenta del broker ya está asociada a otro usuario (p. ej. mismo correo).
            cuenta.refresh_from_db()
            cuenta.estado = CuentaBroker.Estado.RECHAZADA
            cuenta.ultimo_error = 'la cuenta del broker ya está asociada a otro usuario (email_address repetido)'
            with transaction.atomic():
                cuenta.save(update_fields=['estado', 'ultimo_error', 'actualizado_en'])
                _publicar_rechazo(cuenta)
            log.error('Usuario %s: cuenta del broker duplicada; queda RECHAZADA', cuenta.usuario_id)
            return
        log.info('Usuario %s: cuenta creada en el broker (estado %s)', cuenta.usuario_id, cuenta.estado_alpaca)

    elif resultado.tipo == 'RECHAZADO':
        cuenta.estado = CuentaBroker.Estado.RECHAZADA
        cuenta.ultimo_error = resultado.motivo or 'rechazada por el broker'
        with transaction.atomic():
            cuenta.save()
            _publicar_rechazo(cuenta)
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


def _publicar_rechazo(cuenta):
    """E15 con ``estado: REJECTED``: ms01 lo muestra al usuario y ms08 le avisa que corrija sus datos.

    ``campos`` nombra los campos del formulario de ms01 que el broker objetó; ``interno``
    indica que el rechazo no depende del usuario (lo corrige el equipo, no el formulario).
    """
    campos, interno = campos_rechazados(cuenta.ultimo_error)
    sobre = crear_sobre(CUENTA_BROKER_CREADA, {
        'usuarioId': str(cuenta.usuario_id),
        'cuentaExternaId': None,
        'estado': ESTADO_RECHAZADA,
        'motivo': cuenta.ultimo_error[:500],
        'campos': campos,
        'interno': interno,
    })
    EventoOutbox.objects.create(event_id=sobre['eventId'], tipo=CUENTA_BROKER_CREADA, payload=sobre)


def reabrir_cuenta(sobre):
    """``DatosBrokerActualizados`` (ms01): el usuario corrigió sus datos; se reintenta la cuenta.

    Una cuenta RECHAZADA o PENDIENTE vuelve a PENDIENTE sin datos guardados, para que el
    trabajador pida a ms01 los nuevos. Una cuenta ACTIVA no cambia (Alpaca ya la aprobó).
    Devuelve False si el evento estaba repetido.
    """
    datos = datos_de(sobre)
    try:
        usuario_id = uuid.UUID(str(datos.get('usuarioId')))
    except ValueError as exc:
        raise SobreInvalido('datos.usuarioId ausente o no es un UUID') from exc
    with transaction.atomic():
        _, nuevo = EventoInbox.objects.get_or_create(event_id=sobre['eventId'], defaults={'tipo': sobre['tipo']})
        if not nuevo:
            return False
        cuenta, _ = CuentaBroker.objects.select_for_update().get_or_create(usuario_id=usuario_id)
        if cuenta.estado == CuentaBroker.Estado.ACTIVA:
            log.info('Usuario %s corrigió datos con la cuenta ya activa; no se reabre', usuario_id)
            return True
        preparar_reapertura(cuenta)
    log.info('Usuario %s corrigió sus datos: la cuenta se reintenta en el broker', usuario_id)
    return True


def preparar_reapertura(cuenta):
    """Misma preparación del flujo DatosBrokerActualizados, reutilizada por S6-36 sin cuenta externa."""
    cuenta.estado = CuentaBroker.Estado.PENDIENTE
    cuenta.datos_registro = None
    cuenta.intentos = 0
    cuenta.ultimo_error = ''
    cuenta.proximo_intento_en = timezone.now()
    cuenta.save()
