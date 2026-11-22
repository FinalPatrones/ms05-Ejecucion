"""Crea en el broker las cuentas PENDIENTE (HU-08).

Cada --intervalo segundos toma las cuentas PENDIENTE cuyo próximo intento ya
llegó y llama al broker: éxito → ACTIVA + CuentaBrokerCreada en el outbox;
5xx/timeout → backoff; 4xx → RECHAZADA.

El outbox lo publica en RabbitMQ el comando `publicar_outbox`; así, si RabbitMQ
está caído, la creación de cuentas sigue y los eventos se publican después.
"""

import logging
import signal
import time

from django.core.management.base import BaseCommand
from django.db import close_old_connections

from ...broker.fabrica import obtener_broker
from ...servicios.cuentas import procesar_pendientes
from ...servicios.identificacion import procesar_actualizaciones

log = logging.getLogger(__name__)


class Command(BaseCommand):
    help = 'Crea las cuentas pendientes en el broker (con backoff).'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._seguir = True

    def add_arguments(self, parser):
        parser.add_argument('--intervalo', type=float, default=5.0, help='Segundos entre ciclos (5).')
        parser.add_argument('--lote', type=int, default=10, help='Cuentas por ciclo (10).')
        parser.add_argument('--una-vez', action='store_true', help='Ejecuta un solo ciclo y termina.')

    def handle(self, *args, **op):
        self._seguir = True
        signal.signal(signal.SIGTERM, self._detener)
        signal.signal(signal.SIGINT, self._detener)
        broker = obtener_broker()
        log.info('Trabajador de cuentas iniciado (intervalo %ss)', op['intervalo'])

        while self._seguir:
            close_old_connections()
            try:
                procesadas = procesar_pendientes(broker, lote=op['lote'])
                procesar_actualizaciones(broker, lote=op['lote'])
                if procesadas:
                    log.info('%s cuenta(s) procesada(s)', procesadas)
            except Exception:
                log.exception('Error procesando cuentas pendientes')

            if op['una_vez']:
                break
            self._esperar(op['intervalo'])

        log.info('Trabajador de cuentas detenido')

    def _esperar(self, segundos):
        fin = time.monotonic() + segundos
        while self._seguir and time.monotonic() < fin:
            time.sleep(min(0.5, fin - time.monotonic()))

    def _detener(self, _signum, _frame):
        self._seguir = False
