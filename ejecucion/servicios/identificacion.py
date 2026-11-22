"""S6-36 · CU-34/RF-57: HU-08 CA3 (backlog) / HU-05 CA3 (especificación).

El inbox registra la recepción y un trabajo durable. Solo el trabajador llama al puerto del bróker;
resultado y respuesta del outbox se guardan juntos. Ningún valor personal se guarda aquí ni se loguea.
"""

import logging
import uuid
from datetime import datetime, timedelta

from django.db import transaction
from django.utils import timezone

from ..dominio.resultados import ResultadoIdentificacion
from ..identidad.ms01 import IdentificacionRechazada, IdentificacionTemporal, obtener_version_identificacion
from ..infraestructura.identificacion_alpaca import CAMPOS_IDENTIFICACION
from ..mensajeria.sobre import SobreInvalido, crear_sobre, datos_de
from ..models import ActualizacionIdentificacion, CuentaBroker, EventoInbox, EventoOutbox
from .cuentas import calcular_backoff, preparar_reapertura

log = logging.getLogger(__name__)
DATOS_IDENTIFICACION_ACTUALIZADOS = 'DatosIdentificacionActualizados'
# Nombres provisionales acordados con ms01; cambiar aquí si evoluciona el contrato.
CUENTA_BROKER_ACTUALIZADA = 'CuentaBrokerActualizada'
ACTUALIZACION_BROKER_RECHAZADA = 'ActualizacionBrokerRechazada'
ESTADOS_PENDIENTES = (ActualizacionIdentificacion.Estado.PENDIENTE, ActualizacionIdentificacion.Estado.POR_APERTURA)


def _validar(sobre):
    datos = datos_de(sobre)
    try:
        usuario_id = uuid.UUID(str(datos.get('usuarioId')))
        uuid.UUID(str(sobre.get('eventId')))
        ocurrido = datetime.fromisoformat(sobre.get('ocurridoEn', ''))
    except (ValueError, TypeError):
        raise SobreInvalido('Identificación: ids o fecha inválidos') from None
    if (sobre.get('productor') != 'ms01' or not isinstance(sobre.get('version'), int)
            or isinstance(sobre.get('version'), bool) or sobre['version'] != 1
            or ocurrido.utcoffset() != timedelta(0)):
        raise SobreInvalido('Identificación: productor, versión de contrato o fecha UTC inválidos')
    version = datos.get('versionDatos')
    if not isinstance(version, int) or isinstance(version, bool) or not 1 <= version <= 2147483647:
        raise SobreInvalido('Identificación: versionDatos debe ser un entero positivo')
    campos = datos.get('campos')
    if (not isinstance(campos, list) or not campos
            or any(not isinstance(campo, str) or campo not in CAMPOS_IDENTIFICACION for campo in campos)
            or campos != sorted(set(campos))):
        raise SobreInvalido('Identificación: campos debe contener nombres admitidos, ordenados y sin repetidos')
    if (datos.get('origen') not in ('EDICION_PERFIL', 'CORRECCION_RECHAZO')
            or set(datos) != {'usuarioId', 'versionDatos', 'origen', 'campos'}):
        raise SobreInvalido('Identificación: origen inválido o campos adicionales fuera del contrato')
    return usuario_id, version, campos, datos['origen']


def registrar_actualizacion(sobre):
    usuario_id, version, campos, origen = _validar(sobre)
    with transaction.atomic():
        _, nuevo = EventoInbox.objects.get_or_create(event_id=sobre['eventId'], defaults={'tipo': sobre['tipo']})
        if not nuevo:
            return False
        cuenta, _ = CuentaBroker.objects.select_for_update().get_or_create(usuario_id=usuario_id)
        trabajo, creado = ActualizacionIdentificacion.objects.get_or_create(
            usuario_id=usuario_id, version_datos=version,
            defaults={'evento_id': sobre['eventId'], 'campos': campos, 'origen': origen})
        if not creado:
            if trabajo.campos != campos or trabajo.origen != origen:
                raise SobreInvalido('Identificación: una versión ya registrada no puede cambiar de contenido')
            return False
        if _hay_version_posterior(trabajo):
            trabajo.estado = ActualizacionIdentificacion.Estado.OBSOLETA
            trabajo.resuelto_en = timezone.now()
            trabajo.save(update_fields=['estado', 'resuelto_en'])
        elif cuenta.alpaca_account_id is None:
            preparar_reapertura(cuenta)
            trabajo.estado = ActualizacionIdentificacion.Estado.POR_APERTURA
            trabajo.por_apertura = True
            trabajo.save(update_fields=['estado', 'por_apertura'])
        log.info('Identificación: usuario=%s versionDatos=%s estado=%s', usuario_id, version, trabajo.estado)
    return True


def _hay_version_posterior(trabajo):
    return ActualizacionIdentificacion.objects.filter(
        usuario_id=trabajo.usuario_id, version_datos__gt=trabajo.version_datos).exists()


def procesar_actualizaciones(broker, lote=10):
    candidatos = list(ActualizacionIdentificacion.objects.filter(
        estado__in=ESTADOS_PENDIENTES, proximo_intento_en__lte=timezone.now())
        .order_by('proximo_intento_en', 'version_datos').values_list('pk', 'usuario_id')[:lote])
    procesadas = 0
    for evento_id, usuario_id in candidatos:
        with transaction.atomic():
            # Mismo orden de bloqueo que la recepción: cuenta y después trabajo.
            cuenta = CuentaBroker.objects.select_for_update(skip_locked=True).filter(usuario_id=usuario_id).first()
            if cuenta is None:
                continue
            trabajo = ActualizacionIdentificacion.objects.select_for_update(skip_locked=True).filter(
                pk=evento_id, estado__in=ESTADOS_PENDIENTES, proximo_intento_en__lte=timezone.now()).first()
            if trabajo is None:
                continue
            _procesar(trabajo, cuenta, broker)
            procesadas += 1
    return procesadas


def _procesar(trabajo, cuenta, broker):
    if _hay_version_posterior(trabajo):
        trabajo.estado = ActualizacionIdentificacion.Estado.OBSOLETA
        trabajo.resuelto_en = timezone.now()
        trabajo.save(update_fields=['estado', 'resuelto_en'])
        return
    if trabajo.por_apertura:
        _seguir_apertura(trabajo, cuenta)
        return
    if cuenta.alpaca_account_id is None:
        preparar_reapertura(cuenta)
        trabajo.por_apertura = True
        trabajo.estado = ActualizacionIdentificacion.Estado.POR_APERTURA
        trabajo.save(update_fields=['estado', 'por_apertura'])
        return
    try:
        campos = obtener_version_identificacion(trabajo.usuario_id, trabajo.version_datos, trabajo.campos)
    except IdentificacionTemporal:
        _reprogramar(trabajo)
        return
    except IdentificacionRechazada as exc:
        _resolver(trabajo, ResultadoIdentificacion('RECHAZADO', str(exc)))
        return
    resultado = broker.actualizar_identificacion(str(cuenta.alpaca_account_id), campos)
    if resultado.tipo == 'REINTENTAR':
        _reprogramar(trabajo, resultado.esperar_segundos)
    else:
        _resolver(trabajo, resultado)


def _seguir_apertura(trabajo, cuenta):
    """No hace PATCH ni confirma una corrección que aún no llegó al bróker mediante la apertura."""
    if (cuenta.estado == CuentaBroker.Estado.RECHAZADA
            or cuenta.estado == CuentaBroker.Estado.ACTIVA and cuenta.estado_alpaca == 'REJECTED'):
        _resolver(trabajo, ResultadoIdentificacion('RECHAZADO', 'Alpaca rechazó los datos de apertura de la cuenta.'))
    elif cuenta.estado == CuentaBroker.Estado.ACTIVA and cuenta.alpaca_account_id is not None:
        _resolver(trabajo, ResultadoIdentificacion('OK'))
    else:
        trabajo.proximo_intento_en = timezone.now() + timedelta(seconds=5)
        trabajo.save(update_fields=['proximo_intento_en'])


def _reprogramar(trabajo, esperar_segundos=None):
    trabajo.intentos += 1
    espera = calcular_backoff(trabajo.intentos)
    if esperar_segundos is not None:
        espera = max(espera, esperar_segundos)
    trabajo.proximo_intento_en = timezone.now() + timedelta(seconds=espera)
    trabajo.save(update_fields=['intentos', 'proximo_intento_en'])
    log.info('Identificación: usuario=%s versionDatos=%s estado=%s',
             trabajo.usuario_id, trabajo.version_datos, trabajo.estado)


def _resolver(trabajo, resultado):
    """Se llama dentro de la transacción del trabajo: resultado y outbox se confirman o revierten juntos."""
    exito = resultado.tipo == 'OK'
    trabajo.estado = (ActualizacionIdentificacion.Estado.SINCRONIZADO if exito
                      else ActualizacionIdentificacion.Estado.RECHAZADO)
    trabajo.motivo = '' if exito else (resultado.motivo or 'Alpaca no aceptó la actualización.')[:300]
    trabajo.resuelto_en = timezone.now()
    trabajo.save(update_fields=['estado', 'motivo', 'resuelto_en'])
    datos = {'usuarioId': str(trabajo.usuario_id), 'versionDatos': trabajo.version_datos}
    if not exito:
        datos['motivo'] = trabajo.motivo
    tipo = CUENTA_BROKER_ACTUALIZADA if exito else ACTUALIZACION_BROKER_RECHAZADA
    sobre = crear_sobre(tipo, datos)
    EventoOutbox.objects.create(event_id=sobre['eventId'], tipo=tipo, payload=sobre)
    log.info('Identificación: usuario=%s versionDatos=%s estado=%s',
             trabajo.usuario_id, trabajo.version_datos, trabajo.estado)
