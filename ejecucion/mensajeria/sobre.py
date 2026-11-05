"""Formato del sobre (envelope) de los eventos de RabbitMQ.

Es el único módulo que conoce la forma del mensaje. El contrato común
(docs/arquitectura/contratos-eventos.md §1.2) es un JSON **plano**: el sobre y
los datos van al mismo nivel, como lo publican ms01, ms04 y ms06:

    {
      "eventId": "uuid",
      "tipo": "OrdenEjecutada",
      "version": 1,
      "ocurridoEn": "2026-10-29T12:00:00+00:00",
      "productor": "ms05",
      "ordenId": "...", ...
    }

Al leer se acepta también el formato anterior con ``datos`` anidado. En ambos
casos ``leer_sobre`` deja los datos en ``sobre['datos']`` para los servicios.
"""

import json
import uuid

from django.utils import timezone

PRODUCTOR = 'ms05'
CAMPOS_SOBRE = ('eventId', 'tipo', 'version', 'ocurridoEn', 'productor')


class SobreInvalido(ValueError):
    """El mensaje no cumple el formato del sobre."""


def crear_sobre(tipo, datos, event_id=None, version=1):
    """Sobre plano listo para el outbox."""
    sobre = {
        'eventId': str(event_id or uuid.uuid4()),
        'tipo': tipo,
        'version': version,
        'ocurridoEn': timezone.now().isoformat(),
        'productor': PRODUCTOR,
    }
    sobre.update({k: v for k, v in datos.items() if k not in CAMPOS_SOBRE})
    return sobre


def serializar(sobre):
    return json.dumps(sobre, ensure_ascii=False).encode('utf-8')


def leer_sobre(cuerpo):
    try:
        sobre = json.loads(cuerpo)
    except (TypeError, ValueError, UnicodeDecodeError) as exc:
        raise SobreInvalido('el cuerpo no es JSON válido') from exc
    if not isinstance(sobre, dict):
        raise SobreInvalido('el sobre debe ser un objeto JSON')
    try:
        sobre['eventId'] = str(uuid.UUID(str(sobre.get('eventId'))))
    except ValueError as exc:
        raise SobreInvalido('eventId ausente o no es un UUID') from exc
    if not isinstance(sobre.get('tipo'), str) or not sobre['tipo']:
        raise SobreInvalido('tipo ausente')
    datos = sobre.get('datos')
    if datos is None:
        datos = {k: v for k, v in sobre.items() if k not in CAMPOS_SOBRE}
    if not isinstance(datos, dict):
        raise SobreInvalido('datos no es un objeto')
    sobre['datos'] = datos
    return sobre


def datos_de(sobre):
    """Los datos del evento: ``datos`` si viene anidado o, si no, los campos fuera del sobre."""
    datos = sobre.get('datos')
    if isinstance(datos, dict):
        return datos
    return {k: v for k, v in sobre.items() if k not in CAMPOS_SOBRE}
