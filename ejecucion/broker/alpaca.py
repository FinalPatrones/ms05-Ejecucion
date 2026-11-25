"""Adaptador real hacia Alpaca Broker API (capa anticorrupción).

Ningún tipo ni estado de Alpaca sale de este módulo: todo se traduce a
ResultadoCreacion. Nunca se loguean documento, fecha de nacimiento ni tokens.
"""

import logging
import re
import time
import unicodedata
from decimal import Decimal, InvalidOperation
from email.utils import parsedate_to_datetime

import httpx
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from ..dominio.resultados import ResultadoIdentificacion
from ..infraestructura.constructor_solicitud import TipoOrdenNoSoportada
from ..infraestructura.constructores import construir_solicitud
from ..infraestructura.identificacion_alpaca import (
    actualizacion_ya_aplicada,
    campos_permitidos,
    construir_actualizacion,
)
from .puertos import OrdenBroker, ResultadoCreacion, ResultadoOperacion

log = logging.getLogger(__name__)

# Margen para renovar el token antes de que venza.
MARGEN_TOKEN_SEGUNDOS = 60
LARGO_MAXIMO_MOTIVO = 500
# Transferencias que no retienen dinero (su hold_until no cuenta).
TRANSFERENCIA_FALLIDA = ('REJECTED', 'CANCELED', 'RETURNED', 'FAILED')


class DatosIncompletos(ValueError):
    """Al payload del usuario le falta un campo que Alpaca exige."""


class ErrorAutenticacion(Exception):
    """No se pudo obtener el token OAuth2. Es un problema nuestro, no del usuario."""

    def __init__(self, mensaje, codigo=None):
        super().__init__(mensaje)
        self.codigo = codigo


def _requerido(datos, *ruta):
    valor = datos
    for clave in ruta:
        if not isinstance(valor, dict) or valor.get(clave) in (None, '', []):
            raise DatosIncompletos('.'.join(ruta))
        valor = valor[clave]
    return valor


# Letras sin descomposición Unicode que hay que cambiar a mano (ß, æ, ø…).
_EQUIVALENTES_ASCII = str.maketrans({'ß': 'ss', 'Æ': 'AE', 'æ': 'ae', 'Ø': 'O', 'ø': 'o', 'Ł': 'L', 'ł': 'l',
                                     'Đ': 'D', 'đ': 'd', 'Œ': 'OE', 'œ': 'oe'})


def ascii_imprimible(texto):
    """Alpaca solo acepta ASCII imprimible en nombres y dirección: 'Bogotá' → 'Bogota', 'Ñuñoa' → 'Nunoa'.

    Quita tildes y diéresis, cambia las letras especiales y descarta lo que no tenga
    equivalente (caracteres de control o de otros alfabetos). Espacios repetidos se juntan.
    """
    if not isinstance(texto, str):
        return texto
    sin_marcas = ''.join(ch for ch in unicodedata.normalize('NFKD', texto.translate(_EQUIVALENTES_ASCII))
                         if not unicodedata.combining(ch))
    imprimible = ''.join(' ' if ch.isspace() else ch for ch in sin_marcas if ch.isspace() or 32 <= ord(ch) < 127)
    return ' '.join(imprimible.split())


def alfanumerico_ascii(texto):
    """Para ``contact.state``, que Alpaca restringe a letras, números y espacios.

    'Bogotá D.C.' → 'Bogota D C', 'Norte de Santander' queda igual (11-nov: la cuenta se
    rechazó con "state must contain only alphanumeric and space ASCII characters").
    """
    if not isinstance(texto, str):
        return texto
    return ' '.join(''.join(ch if ch.isalnum() else ' ' for ch in ascii_imprimible(texto)).split())


# Campo de Alpaca que nombra el mensaje de rechazo → campo del formulario de ms01 que el
# usuario corrige. El orden importa: 'street_address' antes que 'address'.
_CAMPOS_ALPACA = (
    ('street_address', 'direccion.linea'),
    ('postal_code', 'direccion.codigoPostal'),
    ('city', 'direccion.ciudad'),
    ('state', 'direccion.departamento'),
    ('given_name', 'nombre'),
    ('family_name', 'apellido'),
    ('date_of_birth', 'fechaNacimiento'),
    ('tax_id', 'numeroDocumento'),
    ('country_of_citizenship', 'paisCiudadania'),
    ('country_of_birth', 'paisNacimiento'),
    ('country_of_tax_residence', 'paisResidenciaFiscal'),
    ('country', 'direccion.pais'),
    ('email_address', 'correo'),
    ('phone_number', 'telefono'),
)
# Rechazos que no se arreglan cambiando datos del usuario (mapeo nuestro).
_RECHAZOS_INTERNOS = ('agreement', 'funding_source', 'disclosures', 'falta el dato obligatorio: acuerdos')


def campos_rechazados(motivo):
    """Campos del usuario que el broker objetó, según el texto del rechazo.

    Devuelve ``(campos, interno)``: ``interno`` es verdadero si el rechazo no depende de
    los datos del usuario (p. ej. un acuerdo mal mapeado) y lo debe resolver el equipo.
    """
    texto = (motivo or '').lower()
    campos = []
    for clave, campo in _CAMPOS_ALPACA:
        if re.search(rf'(?<![a-z_]){clave}(?![a-z_])', texto) and campo not in campos:
            campos.append(campo)
            texto = texto.replace(clave, ' ')
    if 'falta el dato obligatorio:' in (motivo or '') and not campos:
        faltante = (motivo or '').split(':', 1)[1].strip()
        campos.append({'nombres': 'nombre', 'apellidos': 'apellido', 'documento': 'numeroDocumento',
                       'direccion': 'direccion.linea'}.get(faltante.split('.')[0], faltante))
    interno = any(m in (motivo or '').lower() for m in _RECHAZOS_INTERNOS)
    return campos, interno


def mapear_a_alpaca(datos):
    """Traduce el payload interno de UsuarioRegistrado al cuerpo de POST /v1/accounts."""
    direccion = _requerido(datos, 'direccion')
    documento = _requerido(datos, 'documento')
    lineas = _requerido(direccion, 'lineas')
    contacto = {
        'email_address': _requerido(datos, 'correo'),
        'phone_number': _requerido(datos, 'telefono'),
        'street_address': [ascii_imprimible(linea) for linea in (lineas if isinstance(lineas, list) else [lineas])],
        'city': ascii_imprimible(_requerido(direccion, 'ciudad')),
        'postal_code': ascii_imprimible(_requerido(direccion, 'codigoPostal')),
        'country': _requerido(direccion, 'pais'),
    }
    if direccion.get('estado'):
        contacto['state'] = alfanumerico_ascii(direccion['estado'])

    pais_ciudadania = _requerido(datos, 'paisCiudadania')
    identidad = {
        'given_name': ascii_imprimible(_requerido(datos, 'nombres')),
        'family_name': ascii_imprimible(_requerido(datos, 'apellidos')),
        'date_of_birth': _requerido(datos, 'fechaNacimiento'),
        'tax_id': _requerido(documento, 'numero'),
        'tax_id_type': documento.get('tipo') or 'NOT_SPECIFIED',
        'country_of_citizenship': pais_ciudadania,
        'country_of_birth': datos.get('paisNacimiento') or pais_ciudadania,
        'country_of_tax_residence': datos.get('paisResidenciaFiscal') or pais_ciudadania,
        'funding_source': datos.get('fuenteFondos') or ['employment_income'],
    }

    divulgaciones = datos.get('divulgaciones') or {}
    acuerdos = _requerido(datos, 'acuerdos')
    return {
        'contact': contacto,
        'identity': identidad,
        'disclosures': {
            'is_control_person': bool(divulgaciones.get('esPersonaDeControl', False)),
            'is_affiliated_exchange_or_finra': bool(divulgaciones.get('afiliadoBolsaOFinra', False)),
            'is_politically_exposed': bool(divulgaciones.get('expuestoPoliticamente', False)),
            'immediate_family_exposed': bool(divulgaciones.get('familiarExpuesto', False)),
        },
        'agreements': [
            {
                'agreement': _requerido(a, 'tipo'),
                'signed_at': _requerido(a, 'firmadoEn'),
                'ip_address': _requerido(a, 'ip'),
            }
            for a in acuerdos
        ],
    }


def _segundos_retry_after(valor):
    if not valor:
        return None
    try:
        return max(0, int(valor))
    except ValueError:
        pass
    try:
        fecha = parsedate_to_datetime(valor)
    except (TypeError, ValueError):
        return None
    return max(0, int((fecha - timezone.now()).total_seconds()))


def _motivo_de(respuesta):
    try:
        cuerpo = respuesta.json()
        mensaje = cuerpo.get('message') if isinstance(cuerpo, dict) else None
    except ValueError:
        mensaje = None
    mensaje = mensaje or respuesta.text or f'HTTP {respuesta.status_code}'
    return mensaje[:LARGO_MAXIMO_MOTIVO]


class AlpacaBrokerCuentas:
    def __init__(self, base_url, token_url, client_id, client_secret, timeout=10.0, http=None):
        if not (token_url and client_id and client_secret):
            raise ImproperlyConfigured('Faltan ALPACA_TOKEN_URL, ALPACA_CLIENT_ID o ALPACA_CLIENT_SECRET')
        self._base_url = base_url.rstrip('/')
        self._token_url = token_url
        self._client_id = client_id
        self._client_secret = client_secret
        self._http = http or httpx.Client(timeout=timeout)
        self._token = None
        self._token_vence = 0.0

    @classmethod
    def desde_settings(cls):
        return cls(
            base_url=settings.ALPACA_BASE_URL,
            token_url=settings.ALPACA_TOKEN_URL,
            client_id=settings.ALPACA_CLIENT_ID,
            client_secret=settings.ALPACA_CLIENT_SECRET,
            timeout=settings.ALPACA_TIMEOUT_SEGUNDOS,
        )

    # --- OAuth2 client credentials ---

    def _obtener_token(self, forzar=False):
        if not forzar and self._token and time.monotonic() < self._token_vence - MARGEN_TOKEN_SEGUNDOS:
            return self._token
        try:
            r = self._http.post(self._token_url, data={
                'grant_type': 'client_credentials',
                'client_id': self._client_id,
                'client_secret': self._client_secret,
            })
        except httpx.HTTPError as exc:
            raise ErrorAutenticacion(f'sin respuesta del servidor de tokens ({type(exc).__name__})') from exc
        if r.status_code != 200:
            raise ErrorAutenticacion(f'el servidor de tokens respondió {r.status_code}', codigo=r.status_code)
        cuerpo = r.json()
        self._token = cuerpo['access_token']
        self._token_vence = time.monotonic() + float(cuerpo.get('expires_in', 0))
        log.info('Token de Alpaca renovado (vence en %ss)', cuerpo.get('expires_in'))
        return self._token

    def _peticion(self, metodo, ruta, **kwargs):
        """Hace la petición autenticada; ante 401 renueva el token una sola vez."""
        renovar_401 = kwargs.pop('renovar_401', True)
        url = f'{self._base_url}{ruta}'
        r = self._http.request(metodo, url, headers={'Authorization': f'Bearer {self._obtener_token()}'}, **kwargs)
        if r.status_code == 401 and renovar_401:
            r = self._http.request(
                metodo, url, headers={'Authorization': f'Bearer {self._obtener_token(forzar=True)}'}, **kwargs)
        return r

    def _peticion_identificacion(self, metodo, cuenta_id, **opciones):
        """S6-36: no repite 4xx, ni siquiera 401. No lee ni registra cuerpos de error."""
        try:
            respuesta = self._peticion(metodo, f'/v1/accounts/{cuenta_id}', renovar_401=False, **opciones)
        except ErrorAutenticacion as exc:
            temporal = exc.codigo is None or exc.codigo == 429 or exc.codigo >= 500
            return None, ResultadoIdentificacion(
                'REINTENTAR' if temporal else 'RECHAZADO', 'No se pudo autorizar la actualización con el bróker.')
        except httpx.HTTPError:
            return None, ResultadoIdentificacion('REINTENTAR', 'El bróker no está disponible temporalmente.')
        except (ValueError, KeyError, TypeError):
            return None, ResultadoIdentificacion('RECHAZADO', 'No se pudo validar la autorización con el bróker.')
        if respuesta.is_success:
            return respuesta, None
        if respuesta.status_code == 429 or respuesta.status_code >= 500:
            return None, ResultadoIdentificacion(
                'REINTENTAR', 'El bróker no está disponible temporalmente.',
                esperar_segundos=_segundos_retry_after(respuesta.headers.get('Retry-After')))
        motivo = ('Alpaca no permite estos cambios en el estado actual de la cuenta.'
                  if respuesta.status_code == 409 else 'Alpaca no aceptó la actualización. Revisa los datos enviados.')
        return None, ResultadoIdentificacion('RECHAZADO', motivo)

    def actualizar_identificacion(self, cuenta_id, campos):
        respuesta, error = self._peticion_identificacion('GET', cuenta_id)
        if error is not None:
            return error
        try:
            cuenta = respuesta.json()
        except ValueError:
            cuenta = None
        if not isinstance(cuenta, dict) or not isinstance(cuenta.get('status'), str):
            return ResultadoIdentificacion('RECHAZADO', 'No se pudo validar el estado de la cuenta en Alpaca.')
        estado = cuenta['status']
        if not set(campos).issubset(campos_permitidos(estado)):
            return ResultadoIdentificacion(
                'RECHAZADO', 'Estos campos no se pueden modificar en el estado actual de la cuenta.',
                estado_externo=estado)
        try:
            cuerpo = construir_actualizacion(campos, ascii_imprimible, alfanumerico_ascii)
        except (KeyError, ValueError):
            return ResultadoIdentificacion('RECHAZADO', 'Los datos no se pueden traducir al formato del bróker.')
        if actualizacion_ya_aplicada(cuenta, cuerpo):
            return ResultadoIdentificacion('OK', estado_externo=estado)
        _, error = self._peticion_identificacion('PATCH', cuenta_id, json=cuerpo)
        return error if error is not None else ResultadoIdentificacion('OK', estado_externo=estado)

    # --- Puerto BrokerCuentas ---

    def crear_cuenta(self, datos):
        try:
            cuerpo = mapear_a_alpaca(datos)
        except DatosIncompletos as exc:
            return ResultadoCreacion.rechazado(f'falta el dato obligatorio: {exc}')

        try:
            r = self._peticion('POST', '/v1/accounts', json=cuerpo)
        except ErrorAutenticacion as exc:
            log.error('No se pudo autenticar con Alpaca: %s', exc)
            return ResultadoCreacion.reintentar(f'autenticación con el broker: {exc}')
        except httpx.TimeoutException:
            log.warning('Timeout creando cuenta en Alpaca')
            return ResultadoCreacion.reintentar('timeout del broker')
        except httpx.HTTPError as exc:
            log.warning('Error de red creando cuenta en Alpaca: %s', type(exc).__name__)
            return ResultadoCreacion.reintentar(f'error de red con el broker ({type(exc).__name__})')

        log.info('Alpaca POST /v1/accounts respondió %s', r.status_code)
        if r.is_success:
            cuenta = r.json()
            return ResultadoCreacion.ok(cuenta['id'], cuenta.get('status', ''))
        if r.status_code == 409:
            return self._resolver_conflicto(cuerpo['contact']['email_address'], r)
        if r.status_code == 429:
            return ResultadoCreacion.reintentar(
                'límite de peticiones del broker (429)', _segundos_retry_after(r.headers.get('Retry-After')))
        if r.status_code >= 500 or r.status_code in (401, 403, 408):
            # 401/403 tras renovar el token es un problema de credenciales nuestras, no del usuario.
            return ResultadoCreacion.reintentar(f'el broker respondió {r.status_code}')
        return ResultadoCreacion.rechazado(_motivo_de(r))

    def _resolver_conflicto(self, correo, respuesta_409):
        """409: ya existe una cuenta con ese correo.

        Pasa si un intento anterior creó la cuenta pero el proceso cayó antes de
        guardar el resultado. Se busca la cuenta y se adopta.
        """
        try:
            r = self._peticion('GET', '/v1/accounts', params={'query': correo})
        except (ErrorAutenticacion, httpx.HTTPError) as exc:
            return ResultadoCreacion.reintentar(f'409 sin poder consultar la cuenta existente ({type(exc).__name__})')
        if not r.is_success:
            return ResultadoCreacion.reintentar(f'409 y la búsqueda de la cuenta respondió {r.status_code}')

        cuentas = r.json() or []
        coincidentes = [
            c for c in cuentas
            if str((c.get('contact') or {}).get('email_address', '')).lower() == correo.lower()
        ]
        if not coincidentes and len(cuentas) == 1:
            coincidentes = cuentas
        if len(coincidentes) == 1:
            cuenta = coincidentes[0]
            log.info('Cuenta existente en Alpaca adoptada tras 409')
            return ResultadoCreacion.ok(cuenta['id'], cuenta.get('status', ''))
        return ResultadoCreacion.rechazado(_motivo_de(respuesta_409))


ESTADOS_RECHAZO_ENVIO = (400, 403, 404, 422)


def _orden_de(cuerpo):
    return OrdenBroker(
        order_id=str(cuerpo['id']),
        estado=str(cuerpo.get('status', '')),
        cantidad_ejecutada=str(cuerpo.get('filled_qty') or '0'),
        precio_promedio=str(cuerpo['filled_avg_price']) if cuerpo.get('filled_avg_price') else None,
        actualizada_en=cuerpo.get('filled_at') or cuerpo.get('updated_at'),
    )


def cuerpo_orden(orden):
    """Entrada compatible: delega al registro de constructores del adaptador."""
    return construir_solicitud(orden)


class AlpacaBrokerOrdenes(AlpacaBrokerCuentas):
    """Órdenes y transferencias en la Broker API con la misma sesión OAuth2."""

    def _llamar(self, metodo, ruta, **kwargs):
        """Petición que nunca lanza: los errores de red y de token vuelven como REINTENTAR."""
        try:
            return self._peticion(metodo, ruta, **kwargs), None
        except ErrorAutenticacion as exc:
            return None, ResultadoOperacion.reintentar(f'autenticación con el broker: {exc}')
        except httpx.HTTPError as exc:
            return None, ResultadoOperacion.reintentar(f'error de red con el broker ({type(exc).__name__})')

    def enviar_orden(self, account_id, orden):
        try:
            cuerpo = cuerpo_orden(orden)
        except TipoOrdenNoSoportada as exc:
            return ResultadoOperacion.rechazado(str(exc), codigo='TIPO_NO_SOPORTADO')
        r, error = self._llamar('POST', f'/v1/trading/accounts/{account_id}/orders', json=cuerpo)
        if error:
            return error
        log.info('Alpaca POST orders respondió %s', r.status_code)
        if r.is_success:
            return ResultadoOperacion.ok(orden=_orden_de(r.json()))
        if r.status_code in (409, 422) and 'client_order_id' in r.text:
            # Un intento anterior ya la creó: se adopta la existente.
            return self._por_client_order_id(account_id, cuerpo['client_order_id'], r)
        if r.status_code == 429 or r.status_code >= 500:
            return ResultadoOperacion.reintentar(f'el broker respondió {r.status_code}')
        if r.status_code in ESTADOS_RECHAZO_ENVIO:
            return ResultadoOperacion.rechazado(_motivo_de(r), codigo=str(r.status_code))
        return ResultadoOperacion.reintentar(f'el broker respondió {r.status_code}')

    def _por_client_order_id(self, account_id, client_order_id, original):
        r, error = self._llamar('GET', f'/v1/trading/accounts/{account_id}/orders:by_client_order_id',
                                params={'client_order_id': client_order_id})
        if error:
            return error
        if r.is_success:
            return ResultadoOperacion.ok(orden=_orden_de(r.json()))
        return ResultadoOperacion.rechazado(_motivo_de(original), codigo=str(original.status_code))

    def cancelar_orden(self, account_id, order_id):
        r, error = self._llamar('DELETE', f'/v1/trading/accounts/{account_id}/orders/{order_id}')
        if error:
            return error
        if r.status_code == 404:
            return ResultadoOperacion.rechazado('orden no encontrada en el broker', codigo='404')
        if r.status_code == 204:
            ultimo = None
            for _ in range(5):
                ultimo = self.consultar_orden(account_id, order_id)
                if ultimo.tipo != 'OK' or ultimo.orden.estado != 'pending_cancel':
                    return ultimo
                time.sleep(0.2)
            return ultimo
        if r.is_success:
            return ResultadoOperacion.ok(orden=_orden_de(r.json()))
        if r.status_code == 429 or r.status_code >= 500:
            return ResultadoOperacion.reintentar(f'cancelación respondió {r.status_code}')
        return ResultadoOperacion.rechazado(_motivo_de(r), codigo=str(r.status_code))

    def consultar_orden(self, account_id, order_id):
        r, error = self._llamar('GET', f'/v1/trading/accounts/{account_id}/orders/{order_id}')
        if error:
            return error
        if r.is_success:
            return ResultadoOperacion.ok(orden=_orden_de(r.json()))
        return ResultadoOperacion.reintentar(f'consulta de la orden respondió {r.status_code}')

    def estado_cuenta(self, account_id):
        r, error = self._llamar('GET', f'/v1/accounts/{account_id}')
        if error or not r.is_success:
            return None
        return str(r.json().get('status') or '') or None

    def transferir(self, account_id, direccion, monto):
        relacion, error = self._relacion_ach(account_id)
        if error:
            return error
        r, error = self._llamar('POST', f'/v1/accounts/{account_id}/transfers', json={
            'transfer_type': 'ach', 'relationship_id': relacion, 'amount': str(monto), 'direction': direccion,
        })
        if error:
            return error
        log.info('Alpaca POST transfers (%s) respondió %s', direccion, r.status_code)
        if r.is_success:
            return ResultadoOperacion.ok(referencia=str(r.json().get('id', '')))
        if r.status_code == 429 or r.status_code >= 500:
            return ResultadoOperacion.reintentar(f'el broker respondió {r.status_code}')
        return ResultadoOperacion.rechazado(_motivo_de(r), codigo=str(r.status_code))

    def consultar_transferencia(self, account_id, transfer_id):
        r, error = self._llamar('GET', f'/v1/accounts/{account_id}/transfers', params={'limit': 100})
        if error:
            return error
        if not r.is_success:
            return ResultadoOperacion.reintentar(f'consulta de transferencias respondió {r.status_code}')
        for t in r.json() or []:
            if str(t.get('id')) == str(transfer_id):
                return ResultadoOperacion.ok(referencia=str(t.get('status') or '').upper(),
                                             motivo=t.get('reason') or None)
        return ResultadoOperacion.reintentar('la transferencia no aparece en el broker')

    def retirable(self, account_id):
        """Efectivo que Alpaca deja retirar ya y cuándo se libera la retención más próxima.

        Alpaca retiene los depósitos ACH unos días (``hold_until``) aunque estén COMPLETE: en ese
        tiempo sirven para comprar, pero una transferencia de salida responde 403. Devuelve
        ``{'cash_withdrawable': Decimal, 'libera_en': datetime | None}`` o None si no responde.
        """
        r, error = self._llamar('GET', f'/v1/trading/accounts/{account_id}/account')
        if error or not r.is_success:
            return None
        try:
            efectivo = Decimal(str(r.json().get('cash_withdrawable') or '0'))
        except (InvalidOperation, ValueError):
            return None
        libera_en = None
        r, error = self._llamar('GET', f'/v1/accounts/{account_id}/transfers',
                                params={'direction': 'INCOMING', 'limit': 100})
        if not error and r.is_success:
            ahora = timezone.now()
            retenidas = [parse_datetime(str(t['hold_until'])) for t in r.json() or []
                         if t.get('hold_until') and str(t.get('status') or '').upper() not in TRANSFERENCIA_FALLIDA]
            futuras = [h for h in retenidas if h and h > ahora]
            libera_en = min(futuras) if futuras else None
        return {'cash_withdrawable': efectivo, 'libera_en': libera_en}

    def _relacion_ach(self, account_id):
        """La relación ACH de la cuenta; si no existe, la crea con la cuenta bancaria ficticia del sandbox."""
        r, error = self._llamar('GET', f'/v1/accounts/{account_id}/ach_relationships')
        if error:
            return None, error
        if r.is_success:
            activas = [a for a in (r.json() or []) if a.get('status') not in ('CANCELED', 'CANCEL_REQUESTED')]
            if activas:
                return str(activas[0]['id']), None
        r, error = self._llamar('POST', f'/v1/accounts/{account_id}/ach_relationships', json={
            'account_owner_name': settings.ALPACA_ACH_TITULAR,
            'bank_account_type': 'CHECKING',
            'bank_account_number': settings.ALPACA_ACH_CUENTA,
            'bank_routing_number': settings.ALPACA_ACH_RUTA,
            'nickname': 'Acciones UD',
        })
        if error:
            return None, error
        if r.is_success:
            return str(r.json()['id']), None
        return None, ResultadoOperacion.reintentar(f'relación ACH respondió {r.status_code}: {_motivo_de(r)}')


def sondear(broker):
    """Prueba la conexión con la Broker API sin exponer credenciales: token y una consulta mínima.

    Devuelve ``(conectado, latencia_ms, detalle)``.
    """
    inicio = time.monotonic()
    try:
        r = broker._peticion('GET', '/v1/accounts', params={'query': 'sondeo-acciones-ud'})  # pylint: disable=protected-access
    except ErrorAutenticacion as exc:
        return False, None, f'autenticación: {exc}'
    except httpx.HTTPError as exc:
        return False, None, f'red: {type(exc).__name__}'
    latencia = int((time.monotonic() - inicio) * 1000)
    if r.is_success:
        return True, latencia, 'ok'
    return False, latencia, f'la Broker API respondió {r.status_code}'
