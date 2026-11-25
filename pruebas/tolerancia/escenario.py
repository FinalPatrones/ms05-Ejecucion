"""Datos y consultas sintéticas de AUD-186; ejecutar únicamente en Docker de QA."""

import argparse
import json
import os
import uuid

USUARIO_QA = '11111111-1111-4111-8111-111111111111'


def preparar(usuario):
    from django.conf import settings

    from ejecucion.models import CuentaBroker, OrdenExterna

    with cliente_mock() as cliente:
        correo = f'qa-{usuario}@example.com'
        respuesta = cliente.post('/v1/accounts', json={'contact': {'email_address': correo}})
        if respuesta.status_code == 409:
            respuesta = cliente.get('/v1/accounts', params={'query': correo})
            respuesta.raise_for_status()
            cuentas = respuesta.json()
            if len(cuentas) != 1:
                raise ValueError('No se pudo identificar la cuenta sintética del mock')
            cuenta = cuentas[0]
        else:
            respuesta.raise_for_status()
            cuenta = respuesta.json()
    anterior = CuentaBroker.objects.filter(usuario_id=usuario).first()
    if (anterior and str(anterior.alpaca_account_id) != cuenta['id']
            and OrdenExterna.objects.filter(usuario_id=usuario).exists()):
        raise ValueError('El mock perdió su cuenta anterior: use otro --usuario para un escenario nuevo')
    asociacion, _ = CuentaBroker.objects.update_or_create(
        usuario_id=usuario,
        defaults={'alpaca_account_id': cuenta['id'], 'estado': CuentaBroker.Estado.ACTIVA,
                  'estado_alpaca': cuenta['status'], 'datos_registro': None, 'ultimo_error': ''},
    )
    return {'usuario_id': str(asociacion.usuario_id), 'cuenta_mock': cuenta,
            'broker': settings.ALPACA_BASE_URL}


def cliente_mock():
    import httpx
    from django.conf import settings

    if settings.ALPACA_BASE_URL != 'http://alpaca-mock:8765':
        raise ValueError('Destino del mock fuera del entorno de QA')
    return httpx.Client(base_url=settings.ALPACA_BASE_URL, trust_env=False, follow_redirects=False, timeout=5)


def publicar(usuario, numero):
    from ejecucion.mensajeria.sobre import crear_sobre
    from ejecucion.models import CuentaBroker

    if not CuentaBroker.objects.filter(usuario_id=usuario, estado=CuentaBroker.Estado.ACTIVA).exists():
        raise ValueError('Ejecute preparar para este usuario antes de publicar órdenes')
    if not 1 <= numero <= 100:
        raise ValueError('--numero debe estar entre 1 y 100')
    sobres = []
    for _ in range(numero):
        sobre = crear_sobre('OrdenLista', {
            'ordenId': str(uuid.uuid4()), 'usuarioId': str(usuario), 'mercadoCodigo': 'NASDAQ',
            'ticker': 'AAPL', 'lado': 'COMPRA', 'tipoOrden': 'MARKET', 'cantidad': '10',
            'moneda': 'USD', 'reservaId': str(uuid.uuid4()), 'precioLimite': None, 'precioStop': None,
        })
        sobre['productor'] = 'ms04'
        sobres.append(sobre)
    return {'publicados_confirmados': publicar_sobres(sobres), 'usuario_id': str(usuario)}


def publicar_sobres(sobres):
    """Conserva el sobre exacto para poder reproducir entregas idénticas de RabbitMQ."""
    import pika
    from django.conf import settings

    from ejecucion.mensajeria.rabbit import conectar
    from ejecucion.mensajeria.sobre import serializar

    eventos = []
    conexion = conectar()
    try:
        canal = conexion.channel()
        canal.confirm_delivery()
        for sobre in sobres:
            canal.basic_publish(
                exchange=settings.RABBITMQ_EXCHANGE, routing_key='OrdenLista', body=serializar(sobre),
                properties=pika.BasicProperties(message_id=sobre['eventId'], content_type='application/json',
                                                delivery_mode=2), mandatory=True,
            )
            eventos.append({'event_id': sobre['eventId'], 'orden_id': sobre['ordenId'], 'sobre': sobre})
    finally:
        conexion.close()
    # No se insertan OrdenExterna ni EventoInbox: eso debe hacerlo el consumidor.
    return eventos


def estado(usuario, orden_id=None):
    from ejecucion.models import CuentaBroker, EventoInbox, EventoOutbox, OrdenExterna

    ordenes = OrdenExterna.objects.filter(usuario_id=usuario)
    if orden_id:
        ordenes = ordenes.filter(orden_id=orden_id)
    return {
        'cuentas': list(CuentaBroker.objects.filter(usuario_id=usuario).values(
            'usuario_id', 'alpaca_account_id', 'estado', 'estado_alpaca')),
        'ordenes': list(ordenes.order_by('-creado_en').values(
            'orden_id', 'estado', 'alpaca_order_id', 'estado_alpaca', 'cantidad_ejecutada',
            'intentos', 'proximo_intento_en', 'ultimo_error')[:50]),
        'inbox_total': EventoInbox.objects.count(),
        'inbox_ultimos': list(EventoInbox.objects.order_by('-procesado_en').values()[:50]),
        'outbox_total': EventoOutbox.objects.count(),
        'outbox_ultimos': list(EventoOutbox.objects.order_by('-creado_en').values()[:50]),
    }


def main():
    # Comprobar antes de django.setup o cualquier llamada/consulta.
    if os.environ.get('DJANGO_SETTINGS_MODULE') != 'config.settings_qa_docker':
        raise SystemExit('Herramienta exclusiva de QA: ejecutar con docker compose exec ms05-web')
    import django
    from django.conf import settings

    django.setup()
    if not getattr(settings, 'QA_DOCKER_INTEGRACION', False):
        raise SystemExit('No está activa la configuración Docker de QA')
    parser = argparse.ArgumentParser(description='Preparación sintética de QA; nunca usar en producción.')
    parser.add_argument('--usuario', type=uuid.UUID, default=uuid.UUID(USUARIO_QA))
    comandos = parser.add_subparsers(dest='comando', required=True)
    comandos.add_parser('preparar')
    publicador = comandos.add_parser('publicar')
    publicador.add_argument('--numero', type=int, default=1)
    consulta = comandos.add_parser('estado')
    consulta.add_argument('--orden', type=uuid.UUID)
    opciones = parser.parse_args()
    if opciones.comando == 'preparar':
        resultado = preparar(opciones.usuario)
    elif opciones.comando == 'publicar':
        resultado = publicar(opciones.usuario, opciones.numero)
    else:
        resultado = estado(opciones.usuario, opciones.orden)
    print(json.dumps(resultado, default=str, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
