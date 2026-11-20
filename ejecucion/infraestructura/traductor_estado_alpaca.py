"""Único mapa de estados del proveedor hacia el vocabulario de la aplicación."""

from ..dominio.estados import EstadoEjecucion, EstadoTransferencia
from ..dominio.resultados import OrdenEjecucion, ResultadoEjecucion


class TraductorEstadoAlpaca:
    ESTADOS_ORDEN = {
        'new': EstadoEjecucion.ENVIADA,
        'accepted': EstadoEjecucion.ENVIADA,
        'pending_new': EstadoEjecucion.ENVIADA,
        'accepted_for_bidding': EstadoEjecucion.ENVIADA,
        'partially_filled': EstadoEjecucion.PARCIAL,
        'filled': EstadoEjecucion.EJECUTADA,
        'pending_cancel': EstadoEjecucion.CANCELACION_PENDIENTE,
        'canceled': EstadoEjecucion.CANCELADA,
        'expired': EstadoEjecucion.EXPIRADA,
        'rejected': EstadoEjecucion.RECHAZADA,
        'done_for_day': EstadoEjecucion.FINALIZADA,
        'suspended': EstadoEjecucion.SUSPENDIDA,
    }
    ESTADOS_TRANSFERENCIA = {
        'COMPLETE': EstadoTransferencia.COMPLETADA,
        'RETURNED': EstadoTransferencia.FALLIDA,
        'REJECTED': EstadoTransferencia.FALLIDA,
        'CANCELED': EstadoTransferencia.FALLIDA,
        'QUEUED': EstadoTransferencia.PENDIENTE,
        'PENDING': EstadoTransferencia.PENDIENTE,
        'SENT_TO_CLEARING': EstadoTransferencia.PENDIENTE,
        'APPROVED': EstadoTransferencia.PENDIENTE,
    }

    @classmethod
    def traducir(cls, estado):
        return cls.ESTADOS_ORDEN.get(estado, EstadoEjecucion.DESCONOCIDA)

    @classmethod
    def orden(cls, orden):
        if orden is None or isinstance(orden, OrdenEjecucion):
            return orden
        return OrdenEjecucion(
            order_id=orden.order_id,
            estado=cls.traducir(orden.estado),
            cantidad_ejecutada=orden.cantidad_ejecutada,
            precio_promedio=orden.precio_promedio,
            actualizada_en=orden.actualizada_en,
            estado_externo=orden.estado,
        )

    @classmethod
    def resultado(cls, resultado):
        if isinstance(resultado, ResultadoEjecucion):
            return resultado
        return ResultadoEjecucion(
            tipo=resultado.tipo,
            orden=cls.orden(resultado.orden),
            referencia=resultado.referencia,
            codigo=resultado.codigo,
            motivo=resultado.motivo,
            estado_transferencia=cls.ESTADOS_TRANSFERENCIA.get(
                resultado.referencia, EstadoTransferencia.DESCONOCIDA),
        )

    @staticmethod
    def cuenta_activa(estado):
        return estado == 'ACTIVE'
