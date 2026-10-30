"""Formato del sobre (envelope) de los eventos de RabbitMQ.

Es el único módulo que conoce la forma del mensaje. Si el equipo define otro
formato común (S3-03), solo cambia este archivo.

    {
      "eventId": "uuid",
      "tipo": "UsuarioRegistrado",
      "version": 1,
      "ocurridoEn": "2026-10-29T12:00:00+00:00",
      "productor": "ms01",
      "datos": {...}
    }
"""

import json
import uuid

from django.utils import timezone

PRODUCTOR = 'ms05'


class SobreInvalido(ValueError):
    """El mensaje no cumple el formato del sobre."""


def crear_sobre(tipo, datos, event_id=None, version=1):
    return {
        'eventId': str(event_id or uuid.uuid4()),
        'tipo': tipo,
        'version': version,
        'ocurridoEn': timezone.now().isoformat(),
        'productor': PRODUCTOR,
        'datos': datos,
    }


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
    if not isinstance(sobre.get('datos'), dict):
        raise SobreInvalido('datos ausente o no es un objeto')
    return sobre
