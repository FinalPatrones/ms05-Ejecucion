"""Publica ``TransferenciaRechazada`` de los rechazos anteriores a la compensación.

Antes de este cambio, una transferencia rechazada por Alpaca quedaba RECHAZADA sin
avisar a ms06: el saldo interno seguía acreditado sin dinero en el broker. Este
comando publica el evento de cada una (una sola vez) para que ms06 la revierta.

    python manage.py compensar_transferencias            # solo lista lo que haría
    python manage.py compensar_transferencias --aplicar  # publica los eventos
"""

from django.core.management.base import BaseCommand

from ...servicios.fondos import OPERACION, publicar_rechazos_pendientes, rechazos_sin_publicar


class Command(BaseCommand):
    help = 'Publica TransferenciaRechazada de las transferencias rechazadas que aún no la tienen.'

    def add_arguments(self, parser):
        parser.add_argument('--aplicar', action='store_true', help='Publica los eventos (sin esto solo lista).')

    def handle(self, *args, **opciones):
        pendientes = rechazos_sin_publicar()
        for t in pendientes:
            self.stdout.write(f'{t.movimiento_id} | {OPERACION[t.direccion]} | USD {t.monto} | '
                              f'usuario {t.usuario_id} | {t.ultimo_error[:80]}')
        if not opciones['aplicar']:
            self.stdout.write(f'{len(pendientes)} por compensar. Repita con --aplicar para publicarlas.')
            return
        publicados = publicar_rechazos_pendientes()
        self.stdout.write(self.style.SUCCESS(f'{publicados} TransferenciaRechazada en el outbox.'))
