"""Trabajador de ms05: todo lo que habla con el broker y con inf02 fuera del consumidor.

En cada vuelta (``--intervalo``, 1 s por defecto):

1. crea las cuentas PENDIENTE en el broker (HU-08);
2. envía las órdenes POR_ENVIAR (S4-07);
3. consulta las órdenes abiertas y publica sus ejecuciones o su cierre;
4. refleja en el broker los depósitos y retiros de ms06, sigue las enviadas hasta que se
   liquidan y publica la compensación de todo rechazo que aún no la tenga;
5. publica el outbox en inf02 con publisher confirms.

Un solo proceso en vez de uno por tarea: la VPS tiene poca memoria. Si inf02 cae,
los pasos 1–4 siguen y los eventos esperan en el outbox.
"""

import logging
import signal
import time

import pika
import pika.exceptions
from django.core.management.base import BaseCommand
from django.db import close_old_connections

from ...broker.fabrica import obtener_broker
from ...mensajeria import rabbit
from ...servicios.cuentas import procesar_pendientes
from ...servicios.fondos import compensar_pendientes, procesar_transferencias, seguir_transferencias
from ...servicios.identificacion import procesar_actualizaciones
from ...servicios.ordenes import procesar_envios, seguir_ordenes
from .publicar_outbox import Command as PublicarOutbox

log = logging.getLogger(__name__)


class Command(BaseCommand):
    help = 'Cuentas, órdenes y transferencias con el broker, y publicación del outbox.'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._seguir = True

    def add_arguments(self, parser):
        parser.add_argument('--intervalo', type=float, default=1.0, help='Segundos entre vueltas (1).')
        parser.add_argument('--una-vez', action='store_true', help='Ejecuta una sola vuelta y termina.')
        parser.add_argument('--sin-rabbit', action='store_true', help='No publica el outbox.')

    def handle(self, *args, **op):
        self._seguir = True
        signal.signal(signal.SIGTERM, self._detener)
        signal.signal(signal.SIGINT, self._detener)
        broker = obtener_broker()
        publicador = PublicarOutbox()
        canal = None
        log.info('Trabajador de ms05 iniciado (intervalo %ss)', op['intervalo'])
        while self._seguir:
            close_old_connections()
            self.vuelta(broker)
            if not op['sin_rabbit']:
                canal = self._publicar(publicador, canal)
            if op['una_vez']:
                break
            self._esperar(op['intervalo'])
        log.info('Trabajador de ms05 detenido')

    @staticmethod
    def vuelta(broker):
        """Un paso de cada tarea; un error en una no detiene las demás."""
        for nombre, tarea in (('cuentas', procesar_pendientes), ('identificación', procesar_actualizaciones),
                              ('envíos', procesar_envios),
                              ('seguimiento', seguir_ordenes), ('transferencias', procesar_transferencias),
                              ('liquidación de transferencias', seguir_transferencias),
                              ('compensaciones', compensar_pendientes)):
            try:
                hechas = tarea(broker)
                if hechas:
                    log.info('%s: %s', nombre, hechas)
            except Exception:  # pylint: disable=broad-exception-caught
                log.exception('Error en la tarea %s', nombre)

    @staticmethod
    def _publicar(publicador, canal):
        try:
            if canal is None or canal.is_closed:
                canal = rabbit.conectar().channel()
                canal.confirm_delivery()
            publicador._publicar_lote(canal)  # pylint: disable=protected-access
            return canal
        except (pika.exceptions.AMQPError, OSError) as exc:
            log.warning('inf02 no disponible (%s); los eventos esperan en el outbox', type(exc).__name__)
            return None

    def _esperar(self, segundos):
        fin = time.monotonic() + segundos
        while self._seguir and time.monotonic() < fin:
            time.sleep(min(0.2, fin - time.monotonic()))

    def _detener(self, _signum, _frame):
        self._seguir = False
