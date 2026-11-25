"""Consultas y publicación QA por JSONL; no ejecuta casos de negocio directamente."""

import json
import os
import sys
from urllib.parse import urlsplit


def configuracion():
    from django.conf import settings

    return {
        'settings': settings.SETTINGS_MODULE, 'broker': settings.ALPACA_BASE_URL,
        'token': settings.ALPACA_TOKEN_URL, 'timeout': settings.ALPACA_TIMEOUT_SEGUNDOS,
        'backend': settings.BROKER_EJECUCION_BACKEND,
        'db_host': settings.DATABASES['default']['HOST'],
        'db_nombre': settings.DATABASES['default']['NAME'],
        'intentos_maximos': settings.ORDENES_INTENTOS_MAXIMOS,
        'rabbit_host': urlsplit(settings.RABBITMQ_URL).hostname,
        'rabbit_vhost': urlsplit(settings.RABBITMQ_URL).path,
    }


def consultar(datos):
    from ejecucion.models import EventoInbox, EventoOutbox, OrdenExterna

    ordenes = OrdenExterna.objects.filter(usuario_id=datos['usuario'])
    ids = list(ordenes.values_list('orden_id', flat=True))
    return {
        'ordenes': list(ordenes.order_by('creado_en').values(
            'orden_id', 'estado', 'alpaca_order_id', 'cantidad_ejecutada', 'intentos',
            'proximo_intento_en', 'creado_en', 'actualizado_en', 'ultimo_error')),
        'inbox': list(EventoInbox.objects.filter(event_id__in=datos.get('eventos', [])).values()),
        'outbox': list(EventoOutbox.objects.filter(payload__ordenId__in=[str(pk) for pk in ids])
                       .order_by('creado_en').values()),
    }


def leer_cola():
    from ejecucion.mensajeria.rabbit import conectar

    conexion = conectar()
    mensajes = []
    try:
        canal = conexion.channel()
        for _ in range(300):
            metodo, _, cuerpo = canal.basic_get('qa.evidencias', auto_ack=False)
            if metodo is None:
                break
            mensajes.append(json.loads(cuerpo))
    finally:
        # Ningún ACK: cerrar devuelve los mensajes a su cola QA, sin eliminarlos.
        conexion.close()
    return mensajes


def atender(datos):
    from pruebas.tolerancia.escenario import preparar, publicar, publicar_sobres

    accion = datos['accion']
    if accion == 'configuracion':
        return configuracion()
    if accion == 'preparar':
        return preparar(datos['usuario'])
    if accion == 'publicar':
        return publicar(datos['usuario'], datos.get('numero', 1))
    if accion == 'republicar':
        return publicar_sobres(datos['sobres'])
    if accion == 'consultar':
        return consultar(datos)
    if accion == 'cola':
        return leer_cola()
    raise ValueError('Operación QA no reconocida')


def main():
    if os.environ.get('DJANGO_SETTINGS_MODULE') != 'config.settings_qa_docker':
        raise SystemExit('Agente exclusivo del contenedor web de QA')
    import django
    from django.db import close_old_connections

    django.setup()
    conf = configuracion()
    esperados = {'broker': 'http://alpaca-mock:8765', 'token': 'http://alpaca-mock:8765/v1/oauth2/token',
                 'backend': 'alpaca', 'db_host': 'postgres', 'db_nombre': 'ejecucion_qa',
                 'rabbit_host': 'rabbit', 'rabbit_vhost': '/%2Fqa'}
    if any(conf[clave] != valor for clave, valor in esperados.items()):
        raise SystemExit('Destinos fuera del entorno QA autorizado')
    for linea in sys.stdin:
        try:
            close_old_connections()
            resultado = {'ok': True, 'datos': atender(json.loads(linea))}
        except Exception as exc:  # pylint: disable=broad-exception-caught
            resultado = {'ok': False, 'error': f'{type(exc).__name__}: {exc}'}
        print(json.dumps(resultado, default=str, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
