"""Campos candidatos de S6-36 y traducción parcial; no contiene valores de usuarios."""

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

CAMPOS_DIRECCION = (
    'direccion.linea', 'direccion.ciudad', 'direccion.departamento', 'direccion.codigoPostal', 'direccion.pais',
)
CAMPOS_IDENTIDAD = (
    'nombre', 'apellido', 'identificacion.tipoDocumento', 'identificacion.numeroDocumento',
    'identificacion.fechaNacimiento', 'identificacion.paisCiudadania', 'identificacion.paisNacimiento',
    'identificacion.paisResidenciaFiscal',
)
CAMPOS_IDENTIFICACION = frozenset(CAMPOS_IDENTIDAD + CAMPOS_DIRECCION)
# Hipótesis conservadora, pendiente de verificar con la cuenta sandbox del proyecto.
CAMPOS_POR_ESTADO_PREDETERMINADOS = {
    'ACTIVE': CAMPOS_DIRECCION,
    'APPROVED': CAMPOS_DIRECCION,
    'SUBMITTED': CAMPOS_IDENTIDAD + CAMPOS_DIRECCION,
    'ACTION_REQUIRED': CAMPOS_IDENTIDAD + CAMPOS_DIRECCION,
    'APPROVAL_PENDING': CAMPOS_IDENTIDAD + CAMPOS_DIRECCION,
    'ACCOUNT_UPDATED': CAMPOS_IDENTIDAD + CAMPOS_DIRECCION,
}
RUTAS_ALPACA = {
    'nombre': ('identity', 'given_name'),
    'apellido': ('identity', 'family_name'),
    'identificacion.tipoDocumento': ('identity', 'tax_id_type'),
    'identificacion.numeroDocumento': ('identity', 'tax_id'),
    'identificacion.fechaNacimiento': ('identity', 'date_of_birth'),
    'identificacion.paisCiudadania': ('identity', 'country_of_citizenship'),
    'identificacion.paisNacimiento': ('identity', 'country_of_birth'),
    'identificacion.paisResidenciaFiscal': ('identity', 'country_of_tax_residence'),
    'direccion.linea': ('contact', 'street_address'),
    'direccion.ciudad': ('contact', 'city'),
    'direccion.departamento': ('contact', 'state'),
    'direccion.codigoPostal': ('contact', 'postal_code'),
    'direccion.pais': ('contact', 'country'),
}


def campos_permitidos(estado):
    configurados = getattr(settings, 'ALPACA_CAMPOS_IDENTIFICACION_POR_ESTADO', None)
    politica = CAMPOS_POR_ESTADO_PREDETERMINADOS if configurados is None else configurados
    if not isinstance(politica, dict):
        raise ImproperlyConfigured('ALPACA_CAMPOS_IDENTIFICACION_POR_ESTADO debe ser un objeto JSON')
    campos = politica.get(estado, ())
    if (not isinstance(campos, (list, tuple))
            or any(not isinstance(campo, str) or campo not in CAMPOS_IDENTIFICACION for campo in campos)):
        raise ImproperlyConfigured('La lista de campos de identificación contiene nombres no admitidos')
    return frozenset(campos)


def construir_actualizacion(campos, normalizar_texto, normalizar_departamento):
    """Solo las claves modificadas; no construye ni reemplaza objetos completos de contacto/identidad."""
    cuerpo = {}
    for campo, valor in campos.items():
        grupo, clave = RUTAS_ALPACA[campo]
        if campo == 'identificacion.tipoDocumento':
            # Mismo criterio de apertura: CC/CE/PASAPORTE no son tax_id_type de Alpaca.
            valor = 'NOT_SPECIFIED'
        elif campo == 'direccion.departamento':
            valor = normalizar_departamento(valor)
        elif campo in ('nombre', 'apellido', 'direccion.linea', 'direccion.ciudad', 'direccion.codigoPostal'):
            valor = normalizar_texto(valor)
        if not valor:
            raise ValueError('Un campo queda vacío después de traducirlo al bróker')
        cuerpo.setdefault(grupo, {})[clave] = [valor] if campo == 'direccion.linea' else valor
    return cuerpo


def actualizacion_ya_aplicada(cuenta, cuerpo):
    """Reconcilia reintentos tras una respuesta perdida, cuando Alpaca devuelve los valores solicitados."""
    return all(isinstance(cuenta.get(grupo), dict)
               and all(cuenta[grupo].get(clave) == valor for clave, valor in valores.items())
               for grupo, valores in cuerpo.items())
