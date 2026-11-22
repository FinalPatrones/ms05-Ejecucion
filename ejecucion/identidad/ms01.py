"""Datos del usuario para abrir su cuenta en el broker, pedidos a ms01 (S3-06, HU-08).

``UsuarioRegistrado`` solo trae nombre, correo, teléfono y roles: la identidad, la
dirección, las declaraciones y los acuerdos firmados (datos sensibles) no viajan por
el bus. ms05 los pide por la red backend a ``GET /interno/usuarios/{id}/datos-broker``
y los traduce al formato interno que ``broker.alpaca.mapear_a_alpaca`` convierte a la
Broker API. Nada de esto se registra en los logs.
"""

import logging
import uuid

import httpx
from django.conf import settings

log = logging.getLogger(__name__)

FUENTES_FONDOS = {
    'EMPLEO': 'employment_income',
    'AHORROS': 'savings',
    'INVERSIONES': 'investments',
    'HERENCIA': 'inheritance',
    'NEGOCIO': 'business_income',
    'FAMILIA': 'family',
}
# Acuerdos de ms01 que existen en Alpaca. Los demás (HABEAS_DATOS, la política de datos de
# Acciones UD) son entre el usuario y la plataforma: no se envían al broker, que rechaza la
# cuenta entera ante un acuerdo que no conoce ("invalid agreement: habeas_datos", 11-nov).
ACUERDOS = {'CLIENTE_ALPACA': 'customer_agreement'}


class DatosNoDisponibles(Exception):
    """ms01 no tiene (aún) los datos del usuario o no respondió; se reintenta más tarde."""


def traducir(respuesta):
    """Respuesta de ms01 → datos internos (mismo formato que esperaba ``UsuarioRegistrado``)."""
    contacto = respuesta.get('contacto') or {}
    identidad = respuesta.get('identidad') or {}
    direccion = contacto.get('direccion') or {}
    declaraciones = respuesta.get('declaraciones') or {}
    datos = {
        'usuarioId': respuesta.get('usuarioId'),
        'correo': contacto.get('correo'),
        'telefono': contacto.get('telefono'),
        'nombres': identidad.get('nombre'),
        'apellidos': identidad.get('apellido'),
        'fechaNacimiento': identidad.get('fechaNacimiento'),
        # Alpaca valida el tipo por país; con NOT_SPECIFIED acepta la cédula o el pasaporte.
        'documento': {'numero': identidad.get('numeroDocumento'), 'tipo': 'NOT_SPECIFIED'},
        'paisCiudadania': identidad.get('paisCiudadania'),
        'paisNacimiento': identidad.get('paisNacimiento'),
        'paisResidenciaFiscal': identidad.get('paisResidenciaFiscal'),
        'direccion': {
            'lineas': [direccion['linea']] if direccion.get('linea') else [],
            'ciudad': direccion.get('ciudad'),
            'estado': direccion.get('departamento'),
            'codigoPostal': direccion.get('codigoPostal'),
            'pais': direccion.get('pais'),
        },
        'fuenteFondos': [FUENTES_FONDOS[f] for f in identidad.get('origenFondos') or [] if f in FUENTES_FONDOS],
        'acuerdos': [
            {'tipo': ACUERDOS[a.get('acuerdo')], 'firmadoEn': a.get('firmadoEn'), 'ip': a.get('ip')}
            for a in respuesta.get('acuerdos') or [] if a.get('acuerdo') in ACUERDOS
        ],
        'divulgaciones': {
            'esPersonaDeControl': bool(declaraciones.get('personaControl')),
            'afiliadoBolsaOFinra': bool(declaraciones.get('afiliadoBolsaFinra')),
            'expuestoPoliticamente': bool(declaraciones.get('politicamenteExpuesto')),
            'familiarExpuesto': bool(declaraciones.get('familiarExpuesto')),
        },
    }
    if not datos['fuenteFondos']:
        datos['fuenteFondos'] = ['employment_income']
    return datos


def obtener_datos_broker(usuario_id, http=None):
    """Datos internos del usuario desde ms01, o ``DatosNoDisponibles``."""
    url = f'{settings.MS01_URL.rstrip("/")}/interno/usuarios/{usuario_id}/datos-broker'
    try:
        r = (http or httpx).get(url, timeout=settings.MS01_TIMEOUT_SEGUNDOS)
    except httpx.HTTPError as exc:
        raise DatosNoDisponibles(f'ms01 no respondió ({type(exc).__name__})') from exc
    if r.status_code == 404:
        raise DatosNoDisponibles('ms01 no tiene los datos del bróker de este usuario')
    if not r.is_success:
        raise DatosNoDisponibles(f'ms01 respondió {r.status_code}')
    return traducir(r.json())


class IdentificacionTemporal(DatosNoDisponibles):
    """Red, timeout, 429 o 5xx de ms01: el trabajador reprograma la lectura con backoff."""


class IdentificacionRechazada(ValueError):
    """Error permanente de lectura/contrato; nunca contiene el cuerpo de la respuesta."""


def obtener_version_identificacion(usuario_id, version_datos, campos, http=None):
    """S6-36: instantánea exacta de ms01, no los datos actuales de otra edición posterior."""
    url = (f'{settings.MS01_URL.rstrip("/")}/interno/usuarios/{usuario_id}'
           f'/identificacion/versiones/{version_datos}')
    try:
        respuesta = (http or httpx).get(url, timeout=settings.MS01_TIMEOUT_SEGUNDOS)
    except httpx.HTTPError:
        raise IdentificacionTemporal('ms01 no está disponible temporalmente.') from None
    if respuesta.status_code == 429 or respuesta.status_code >= 500:
        raise IdentificacionTemporal('ms01 no está disponible temporalmente.')
    if not respuesta.is_success:
        raise IdentificacionRechazada('No se pudo consultar la versión de identificación en ms01.')
    try:
        datos = respuesta.json()
        if (not isinstance(datos, dict) or uuid.UUID(str(datos.get('usuarioId'))) != usuario_id
                or not isinstance(datos.get('versionDatos'), int)
                or isinstance(datos.get('versionDatos'), bool) or datos['versionDatos'] != version_datos):
            raise ValueError
        valores = datos.get('campos')
        if (not isinstance(valores, dict) or set(valores) != set(campos)
                or any(not isinstance(valor, str) or not valor.strip() for valor in valores.values())):
            raise ValueError
    except (ValueError, TypeError):
        raise IdentificacionRechazada('La versión de identificación de ms01 no coincide con el evento.') from None
    return valores
