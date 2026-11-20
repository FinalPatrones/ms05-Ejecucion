"""Envío de órdenes al broker y seguimiento de sus ejecuciones (S4-07 · HU-26 · RF-15 · RF-41).

1. ``registrar_orden_lista``: el consumidor anota la ``OrdenLista`` de ms04 (inbox +
   ``OrdenExterna`` POR_ENVIAR) sin llamar al broker; una caída de Alpaca no frena la cola.
2. ``procesar_envios``: el trabajador la envía con ``client_order_id`` = ID de ms04
   (idempotente). Un rechazo del broker publica ``OrdenRechazada`` (origen BROKER); tras
   los reintentos, o sin cuenta en el broker, ``OrdenRechazada`` con origen ENVIO.
3. ``seguir_ordenes``: consulta las órdenes abiertas. Cada aumento de la cantidad
   ejecutada es una ejecución: ``OrdenEjecucionParcial`` o, al completarse,
   ``OrdenEjecutada``, con la porción y su precio (calculado desde el acumulado). Una
   orden cancelada, vencida o rechazada en el broker publica ``OrdenRechazada``.

Los eventos van al outbox en la misma transacción que el cambio de estado.
"""

import logging
import uuid
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from ..dominio.broker_ejecucion import BrokerEjecucion
from ..dominio.estados import EstadoEjecucion
from ..mensajeria.sobre import SobreInvalido, crear_sobre, datos_de
from ..models import CuentaBroker, EventoInbox, EventoOutbox, OrdenExterna
from .cuentas import asegurar_cuenta, calcular_backoff

log = logging.getLogger(__name__)

ORDEN_LISTA = 'OrdenLista'
ORDEN_EJECUTADA = 'OrdenEjecutada'
ORDEN_EJECUCION_PARCIAL = 'OrdenEjecucionParcial'
ORDEN_RECHAZADA = 'OrdenRechazada'
ESTADOS_FINALES_SIN_LLENAR = (
    EstadoEjecucion.CANCELADA, EstadoEjecucion.EXPIRADA, EstadoEjecucion.RECHAZADA,
    EstadoEjecucion.FINALIZADA, EstadoEjecucion.SUSPENDIDA,
)
CUATRO_DECIMALES = Decimal('0.0001')
CANCELACION_BROKER_CONFIRMADA = 'CancelacionBrokerConfirmada'
TIPOS_ORDEN = ('MARKET', 'LIMIT', 'STOP_LOSS', 'TAKE_PROFIT')


class ServicioEjecucion:
    """Casos de uso existentes; solo el puerto conoce al proveedor seleccionado."""

    def __init__(self, broker: BrokerEjecucion | None = None):
        self.broker = broker

    def enviar_orden(self, account_id, orden):
        return self.broker.enviar_orden(account_id, orden)

    def cancelar_orden(self, account_id, order_id):
        return self.broker.cancelar_orden(account_id, order_id)

    def consultar_estado(self, account_id, order_id):
        return self.broker.consultar_estado(account_id, order_id)

    def crear_cuenta(self, datos):
        return self.broker.crear_cuenta(datos)

    def _decimal(self, valor, campo):
        try:
            numero = Decimal(str(valor))
        except (InvalidOperation, TypeError) as exc:
            raise SobreInvalido(f'{campo} no es un decimal') from exc
        if not numero.is_finite():
            raise SobreInvalido(f'{campo} no es un decimal')
        return numero

    def _uuid(self, valor, campo, opcional=False):
        if opcional and not valor:
            return None
        try:
            return uuid.UUID(str(valor))
        except ValueError as exc:
            raise SobreInvalido(f'{campo} ausente o no es un UUID') from exc

    def registrar_orden_lista(self, sobre):
        """Anota la orden para enviarla. Devuelve False si el evento ya se había procesado."""
        d = datos_de(sobre)
        lado = d.get('lado')
        tipo = d.get('tipoOrden')
        if lado not in ('COMPRA', 'VENTA') or tipo not in TIPOS_ORDEN or not d.get('ticker'):
            raise SobreInvalido('lado, tipoOrden o ticker fuera del contrato')
        campos = {
            'usuario_id': self._uuid(d.get('usuarioId'), 'usuarioId'),
            'reserva_id': self._uuid(d.get('reservaId'), 'reservaId', opcional=True),
            'comisionista_id': self._uuid(d.get('comisionistaId'), 'comisionistaId', opcional=True),
            'mercado_codigo': d.get('mercadoCodigo') or '',
            'ticker': d['ticker'],
            'lado': lado,
            'tipo_orden': tipo,
            'cantidad': self._decimal(d.get('cantidad'), 'cantidad'),
            'precio_limite': (self._decimal(d['precioLimite'], 'precioLimite')
                              if d.get('precioLimite') is not None else None),
            'precio_stop': self._decimal(d['precioStop'], 'precioStop') if d.get('precioStop') is not None else None,
        }
        if tipo in ('STOP_LOSS', 'TAKE_PROFIT') and lado != 'VENTA':
            raise SobreInvalido('las órdenes condicionales solo pueden ser de venta')
        if tipo in ('LIMIT', 'TAKE_PROFIT') and (campos['precio_limite'] is None or campos['precio_limite'] <= 0):
            raise SobreInvalido('precioLimite obligatorio para este tipo de orden')
        if tipo == 'STOP_LOSS' and (campos['precio_stop'] is None or campos['precio_stop'] <= 0):
            raise SobreInvalido('precioStop obligatorio para STOP_LOSS')
        if tipo in ('MARKET', 'LIMIT', 'TAKE_PROFIT') and campos['precio_stop'] is not None:
            raise SobreInvalido('precioStop no aplica a este tipo de orden')
        if tipo in ('MARKET', 'STOP_LOSS') and campos['precio_limite'] is not None:
            raise SobreInvalido('precioLimite no aplica a este tipo de orden')
        orden_id = self._uuid(d.get('ordenId'), 'ordenId')
        with transaction.atomic():
            _, nuevo = EventoInbox.objects.get_or_create(event_id=sobre['eventId'], defaults={'tipo': sobre['tipo']})
            if not nuevo:
                return False
            OrdenExterna.objects.get_or_create(orden_id=orden_id, defaults=campos)
        log.info('Orden %s %s %s %s lista para enviar', orden_id, lado, campos['cantidad'], campos['ticker'])
        return True

    def _datos_comunes(self, orden):
        return {
            'ordenId': str(orden.orden_id),
            'usuarioId': str(orden.usuario_id),
            'comisionistaId': str(orden.comisionista_id) if orden.comisionista_id else None,
            'mercadoCodigo': orden.mercado_codigo,
            'ticker': orden.ticker,
            'lado': orden.lado,
            'tipoOrden': orden.tipo_orden,
            'cantidad': self._texto(orden.cantidad),
            'precioLimite': self._texto(orden.precio_limite) if orden.precio_limite is not None else None,
            'precioStop': self._texto(orden.precio_stop) if orden.precio_stop is not None else None,
            'moneda': 'USD',
            'reservaId': str(orden.reserva_id) if orden.reserva_id else None,
        }

    def _texto(self, numero):
        texto = format(Decimal(numero).normalize(), 'f')
        return texto if texto != '-0' else '0'

    def _publicar(self, tipo, datos):
        sobre = crear_sobre(tipo, datos)
        EventoOutbox.objects.create(event_id=sobre['eventId'], tipo=tipo, payload=sobre)

    def _rechazar(self, orden, origen, motivo, codigo=None):
        orden.estado = OrdenExterna.Estado.FALLIDA if origen == 'ENVIO' else OrdenExterna.Estado.RECHAZADA
        orden.ultimo_error = (motivo or '')[:500]
        orden.save()
        datos = self._datos_comunes(orden)
        datos.update({'origen': origen, 'codigo': codigo, 'motivo': motivo,
                      'cantidadEjecutada': self._texto(orden.cantidad_ejecutada)})
        self._publicar(ORDEN_RECHAZADA, datos)
        log.warning('Orden %s rechazada (%s): %s', orden.orden_id, origen, motivo)

    def _cuenta_de(self, orden):
        return CuentaBroker.objects.filter(usuario_id=orden.usuario_id).first()

    def procesar_envios(self, lote=20):
        """Envía al broker las órdenes POR_ENVIAR cuyo próximo intento ya llegó."""
        ids = list(OrdenExterna.objects.filter(estado=OrdenExterna.Estado.POR_ENVIAR,
                                               proximo_intento_en__lte=timezone.now())
                   .order_by('proximo_intento_en').values_list('pk', flat=True)[:lote])
        procesadas = 0
        for pk in ids:
            with transaction.atomic():
                orden = (OrdenExterna.objects.select_for_update(skip_locked=True)
                         .filter(pk=pk, estado=OrdenExterna.Estado.POR_ENVIAR).first())
                if orden is None:
                    continue
                self._enviar(orden)
                procesadas += 1
        return procesadas

    def _reintentar(self, orden, motivo):
        orden.intentos += 1
        if orden.intentos >= settings.ORDENES_INTENTOS_MAXIMOS:
            self._rechazar(orden, 'ENVIO', f'No se pudo enviar la orden al broker: {motivo}')
            return
        orden.ultimo_error = motivo[:500]
        espera = (self.broker.espera_reintento(orden.intentos, tope=30) if self.broker is not None
                  else calcular_backoff(orden.intentos, tope=30))
        orden.proximo_intento_en = timezone.now() + timedelta(seconds=espera)
        orden.save()
        log.warning('Orden %s: intento %s fallido (%s)', orden.orden_id, orden.intentos, motivo)

    def _esperar_cuenta(self, orden, motivo):
        """La cuenta aún no existe o Alpaca no la activó: la orden espera sin gastar intentos."""
        if timezone.now() - orden.creado_en > timedelta(seconds=settings.ORDENES_ESPERA_CUENTA_SEGUNDOS):
            self._rechazar(orden, 'ENVIO', f'La cuenta en el broker no quedó lista a tiempo: {motivo}')
            return
        orden.ultimo_error = motivo[:500]
        orden.proximo_intento_en = timezone.now() + timedelta(seconds=10)
        orden.save()

    def _cuenta_lista(self, cuenta):
        """True si Alpaca ya activó la cuenta (consulta su estado si todavía no lo estaba)."""
        if self.broker.cuenta_activa(cuenta.estado_alpaca):
            return True
        estado = self.broker.estado_cuenta(str(cuenta.alpaca_account_id))
        if estado and estado != cuenta.estado_alpaca:
            cuenta.estado_alpaca = estado
            cuenta.save(update_fields=['estado_alpaca', 'actualizado_en'])
        return self.broker.cuenta_activa(estado)

    def _enviar(self, orden):
        cuenta = self._cuenta_de(orden) or asegurar_cuenta(orden.usuario_id)
        if cuenta.estado == CuentaBroker.Estado.RECHAZADA:
            self._rechazar(orden, 'ENVIO', f'El broker rechazó la cuenta del usuario: {cuenta.ultimo_error}')
            return
        if cuenta.estado != CuentaBroker.Estado.ACTIVA or not cuenta.alpaca_account_id:
            self._esperar_cuenta(orden, 'la cuenta del usuario en el broker aún se está creando')
            return
        if not self._cuenta_lista(cuenta):
            self._esperar_cuenta(orden, f'el broker aún no aprueba la cuenta ({cuenta.estado_alpaca})')
            return
        resultado = self.broker.enviar_orden(str(cuenta.alpaca_account_id), {
            'ordenId': str(orden.orden_id), 'ticker': orden.ticker, 'lado': orden.lado,
            'tipoOrden': orden.tipo_orden, 'cantidad': self._texto(orden.cantidad),
            'precioLimite': self._texto(orden.precio_limite) if orden.precio_limite is not None else None,
            'precioStop': self._texto(orden.precio_stop) if orden.precio_stop is not None else None,
        })
        if resultado.tipo == 'OK':
            orden.alpaca_order_id = resultado.orden.order_id
            orden.estado_alpaca = resultado.orden.estado_externo
            orden.estado = OrdenExterna.Estado.ENVIADA
            orden.ultimo_error = ''
            orden.save()
            log.info('Orden %s enviada al broker (%s)', orden.orden_id, orden.estado_alpaca)
            self._aplicar(orden, resultado.orden)
        elif resultado.tipo == 'RECHAZADO':
            self._rechazar(orden, 'BROKER', resultado.motivo, resultado.codigo)
        else:
            self._reintentar(orden, resultado.motivo or 'falla temporal del broker')

    def seguir_ordenes(self, lote=50):
        """Consulta las órdenes abiertas y publica sus ejecuciones o su cierre."""
        ids = list(OrdenExterna.objects.filter(estado__in=OrdenExterna.ABIERTAS)
                   .order_by('actualizado_en').values_list('pk', flat=True)[:lote])
        cambios = 0
        for pk in ids:
            with transaction.atomic():
                orden = (OrdenExterna.objects.select_for_update(skip_locked=True)
                         .filter(pk=pk, estado__in=OrdenExterna.ABIERTAS).first())
                if orden is None:
                    continue
                cuenta = self._cuenta_de(orden)
                resultado = self.broker.consultar_estado(str(cuenta.alpaca_account_id), orden.alpaca_order_id)
                if resultado.tipo != 'OK':
                    log.warning('No se pudo consultar la orden %s: %s', orden.orden_id, resultado.motivo)
                    continue
                cambios += int(self._aplicar(orden, resultado.orden))
        return cambios

    def _aplicar(self, orden, estado):
        """Publica lo nuevo de la orden en el self.broker. Devuelve True si hubo cambios."""

        acumulada = Decimal(estado.cantidad_ejecutada or '0')
        cambio = False

        abierta = orden.estado in OrdenExterna.ABIERTAS
        cancelada = orden.estado == OrdenExterna.Estado.CANCELADA

        # Solo se aceptan nuevas ejecuciones para órdenes abiertas
        # o canceladas, porque estas últimas pueden recibir fills tardíos.
        if (
            acumulada > orden.cantidad_ejecutada
            and estado.precio_promedio
            and (abierta or cancelada)
        ):
            delta = acumulada - orden.cantidad_ejecutada

            valor = acumulada * Decimal(estado.precio_promedio)

            precio = (
                (valor - orden.valor_ejecutado) / delta
            ).quantize(CUATRO_DECIMALES, ROUND_HALF_UP)

            completa = acumulada >= orden.cantidad

            orden.cantidad_ejecutada = acumulada
            orden.valor_ejecutado = valor

            # Una orden cancelada conserva su estado terminal,
            # aunque lleguen ejecuciones tardías.
            if abierta:
                orden.estado = (
                    OrdenExterna.Estado.EJECUTADA
                    if completa
                    else OrdenExterna.Estado.PARCIAL
                )

            datos = self._datos_comunes(orden)

            datos.update({
                'ejecucionId': f'{estado.order_id}:{self._texto(acumulada)}',
                'cantidadEjecutada': self._texto(delta),
                'precioEjecucion': self._texto(precio),
                'cantidadAcumulada': self._texto(acumulada),
                'cantidadPendiente': self._texto(
                    max(orden.cantidad - acumulada, Decimal('0'))
                ),
                'ejecutadaEn': estado.actualizada_en or timezone.now().isoformat(),
                'ordenExternaId': estado.order_id,
            })

            # Si la orden ya estaba cancelada, el fill tardío no debe
            # generar OrdenEjecutada ni cambiar su estado.
            if cancelada:
                tipo_evento = ORDEN_EJECUCION_PARCIAL
            else:
                tipo_evento = (
                    ORDEN_EJECUTADA
                    if completa
                    else ORDEN_EJECUCION_PARCIAL
                )

            self._publicar(tipo_evento, datos)

            log.info(
                'Orden %s: ejecutadas %s de %s a %s',
                orden.orden_id,
                acumulada,
                orden.cantidad,
                precio
            )

            cambio = True

        orden.estado_alpaca = estado.estado_externo

        # La cancelación solo se procesa si la orden sigue abierta.
        # Al cambiarla a CANCELADA, las siguientes consultas no volverán
        # a publicar CancelacionBrokerConfirmada.
        if (
            orden.estado in OrdenExterna.ABIERTAS
            and estado.estado in ESTADOS_FINALES_SIN_LLENAR
        ):
            if estado.estado == EstadoEjecucion.CANCELADA and orden.cancelacion_solicitada:
                orden.estado = OrdenExterna.Estado.CANCELADA

                orden.save()

                self._publicar(CANCELACION_BROKER_CONFIRMADA, {
                    'ordenId': str(orden.orden_id),
                    'usuarioId': str(orden.usuario_id),
                    'cantidadEjecutada': self._texto(orden.cantidad_ejecutada),
                    'cantidadPendiente': self._texto(
                        max(
                            orden.cantidad - orden.cantidad_ejecutada,
                            Decimal('0')
                        )
                    ),
                    'fechaConfirmacion': (
                        estado.actualizada_en
                        or timezone.now().isoformat()
                    ),
                })

                log.info(
                    'Orden %s: cancelación confirmada por el broker',
                    orden.orden_id
                )

                return True

            self._rechazar(
                orden,
                'BROKER',
                f'Orden {estado.estado_externo} en el broker',
                estado.estado_externo
            )

            return True

        orden.save()

        return cambio
