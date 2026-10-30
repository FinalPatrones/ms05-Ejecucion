"""Crea en el broker las cuentas PENDIENTE y publica el outbox.

Cada --intervalo segundos:
1. Toma las cuentas PENDIENTE cuyo próximo intento ya llegó y llama al broker
   (éxito → ACTIVA + CuentaBrokerCreada en el outbox; 5xx/timeout → backoff;
   4xx → RECHAZADA).
2. Publica en RabbitMQ los eventos pendientes del outbox.

Si RabbitMQ está caído, la creación de cuentas sigue; el outbox se publica después.
"""

import logging
import signal
import time

from django.core.management.base import BaseCommand
from django.db import close_old_connections

from ...broker.fabrica import obtener_broker
from ...mensajeria.rabbit import Publicador
from ...servicios.cuentas import procesar_pendientes, publicar_outbox

log = logging.getLogger(__name__)


class Command(BaseCommand):
    help = 'Crea las cuentas pendientes en el broker (con backoff) y publica el outbox.'

    def add_arguments(self, parser):
        parser.add_argument('--intervalo', type=float, default=5.0, help='Segundos entre ciclos (5).')
        parser.add_argument('--lote', type=int, default=10, help='Cuentas por ciclo (10).')
        parser.add_argument('--una-vez', action='store_true', help='Ejecuta un solo ciclo y termina.')
        parser.add_argument('--sin-outbox', action='store_true', help='No publica el outbox (sin RabbitMQ).')

    def handle(self, *args, **op):
        self._seguir = True
        signal.signal(signal.SIGTERM, self._detener)
        signal.signal(signal.SIGINT, self._detener)
        broker = obtener_broker()
        self._publicador = None
        log.info('Trabajador de cuentas iniciado (intervalo %ss)', op['intervalo'])

        while self._seguir:
            close_old_connections()
            try:
                procesadas = procesar_pendientes(broker, lote=op['lote'])
                if procesadas:
                    log.info('%s cuenta(s) procesada(s)', procesadas)
            except Exception:
                log.exception('Error procesando cuentas pendientes')

            if not op['sin_outbox']:
                self._publicar()

            if op['una_vez']:
                break
            self._esperar(op['intervalo'])

        if self._publicador:
            self._publicador.cerrar()
        log.info('Trabajador de cuentas detenido')

    def _publicar(self):
        try:
            if self._publicador is None:
                self._publicador = Publicador()
            publicados = publicar_outbox(self._publicador)
            if publicados:
                log.info('%s evento(s) publicado(s)', publicados)
        except Exception as exc:
            log.warning('No se pudo publicar el outbox (%s); se reintenta en el siguiente ciclo',
                        type(exc).__name__)
            if self._publicador:
                try:
                    self._publicador.cerrar()
                except Exception:
                    pass
            self._publicador = None

    def _esperar(self, segundos):
        fin = time.monotonic() + segundos
        while self._seguir and time.monotonic() < fin:
            time.sleep(min(0.5, fin - time.monotonic()))

    def _detener(self, signum, frame):
        self._seguir = False
