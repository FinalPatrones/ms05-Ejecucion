import secrets

from django.conf import settings
from django.db import transaction
from django.db.models import Count
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_http_methods

from .broker.fabrica import obtener_broker
from .models import CuentaBroker, OrdenExterna, Transferencia
from .servicios.ordenes import _aplicar


def _token_interno_valido(request):
    """Valida que la solicitud provenga de otro servicio backend."""
    token_configurado = getattr(settings, 'INTERNAL_TOKEN', '')
    token_recibido = request.headers.get('X-Internal-Token', '')

    return bool(
        token_configurado
        and token_recibido
        and secrets.compare_digest(token_configurado, token_recibido)
    )


def _requiere_token_interno(request):
    if not _token_interno_valido(request):
        return JsonResponse(
            {'detail': 'No autorizado'},
            status=401
        )
    return None


@require_GET
def estado_cuenta(request, usuario_id):
    """GET /interno/cuentas/{usuarioId}: estado de la cuenta del usuario en el broker.

    Solo se expone en la red backend (no se publica en inf01).
    """
    error = _requiere_token_interno(request)
    if error:
        return error

    cuenta = CuentaBroker.objects.filter(usuario_id=usuario_id).first()

    if cuenta is None:
        return JsonResponse({
            'error': 'cuenta no encontrada',
            'usuarioId': str(usuario_id)
        }, status=404)

    rechazada = cuenta.estado == CuentaBroker.Estado.RECHAZADA

    return JsonResponse({
        'usuarioId': str(cuenta.usuario_id),
        'estado': cuenta.estado,
        'estadoBroker': cuenta.estado_alpaca or None,
        'alpacaAccountId': str(cuenta.alpaca_account_id) if cuenta.alpaca_account_id else None,
        'intentos': cuenta.intentos,
        'motivo': cuenta.ultimo_error if rechazada else None,
        'actualizadoEn': cuenta.actualizado_en.isoformat(),
    })


@require_GET
def estado_externo(request, orden_id):
    """Consulta el estado de una orden en Alpaca y sincroniza sus cambios."""
    error = _requiere_token_interno(request)
    if error:
        return error

    orden = OrdenExterna.objects.filter(orden_id=orden_id).first()

    if orden is None:
        return JsonResponse({'detail': 'orden no encontrada'}, status=404)

    cuenta = CuentaBroker.objects.filter(usuario_id=orden.usuario_id).first()

    if cuenta is None or not cuenta.alpaca_account_id or not orden.alpaca_order_id:
        return JsonResponse({
            'detail': 'orden aún no disponible en el broker'
        }, status=409)

    resultado = obtener_broker().consultar_orden(
        str(cuenta.alpaca_account_id),
        orden.alpaca_order_id
    )

    if resultado.tipo == 'RECHAZADO':
        return JsonResponse({
            'detail': resultado.motivo or 'no fue posible consultar el broker'
        }, status=502)

    if not resultado.orden:
        return JsonResponse({
            'detail': 'el broker no devolvió información de la orden'
        }, status=502)

    with transaction.atomic():
        actual = OrdenExterna.objects.select_for_update().get(pk=orden.pk)

        _aplicar(actual, resultado.orden)

        actual.refresh_from_db()

        return JsonResponse(_respuesta_orden(actual))


def _respuesta_orden(orden):
    pendiente = max(orden.cantidad - orden.cantidad_ejecutada, 0)

    return {
        'ordenId': str(orden.orden_id),
        'estado': orden.estado,
        'estadoBroker': orden.estado_alpaca or None,
        'alpacaOrderId': orden.alpaca_order_id or None,
        'cantidad': str(orden.cantidad),
        'cantidadEjecutada': str(orden.cantidad_ejecutada),
        'cantidadPendiente': str(pendiente),
        'cancelacionSolicitada': orden.cancelacion_solicitada,
        'actualizadoEn': orden.actualizado_en.isoformat(),
    }


@csrf_exempt
@require_http_methods(['POST'])
def cancelar_orden(request, orden_id):
    """Solicita al broker cancelar una orden o su remanente."""
    error = _requiere_token_interno(request)
    if error:
        return error

    orden = OrdenExterna.objects.filter(orden_id=orden_id).first()

    if orden is None:
        return JsonResponse({'detail': 'orden no encontrada'}, status=404)

    if not orden.alpaca_order_id:
        return JsonResponse({
            'detail': 'la orden aún no fue enviada al broker'
        }, status=409)

    cuenta = CuentaBroker.objects.filter(usuario_id=orden.usuario_id).first()

    if cuenta is None or not cuenta.alpaca_account_id:
        return JsonResponse({
            'detail': 'cuenta del broker no disponible'
        }, status=503)

    # Registrar la solicitud antes de comunicarse con el broker.
    with transaction.atomic():
        orden = OrdenExterna.objects.select_for_update().get(pk=orden.pk)

        if orden.estado == OrdenExterna.Estado.RECHAZADA:
            return JsonResponse({
                'detail': 'la orden no se encuentra en un estado cancelable'
            }, status=409)

        orden.cancelacion_solicitada = True
        orden.save(update_fields=[
            'cancelacion_solicitada',
            'actualizado_en'
        ])

    # La solicitud puede llegar al broker aunque se pierda la respuesta.
    # Por eso, ante un error temporal no se elimina cancelacion_solicitada.
    resultado = obtener_broker().cancelar_orden(
        str(cuenta.alpaca_account_id),
        orden.alpaca_order_id
    )

    if resultado.tipo == 'REINTENTAR':
        return JsonResponse({
            'detail': resultado.motivo or 'broker no disponible',
            'cancelacionSolicitada': True
        }, status=503)

    if resultado.tipo == 'RECHAZADO':
        # Solo se limpia la marca cuando el broker confirma que rechazó
        # la solicitud de cancelación.
        with transaction.atomic():
            actual = OrdenExterna.objects.select_for_update().get(pk=orden.pk)

            actual.cancelacion_solicitada = False
            actual.save(update_fields=[
                'cancelacion_solicitada',
                'actualizado_en'
            ])

        return JsonResponse({
            'detail': resultado.motivo or 'cancelación rechazada'
        }, status=409)

    if not resultado.orden:
        # No se recibió confirmación suficiente. Se conserva la marca
        # para que una consulta posterior pueda reconciliar el estado.
        return JsonResponse({
            'detail': 'el broker no devolvió el estado de la orden',
            'cancelacionSolicitada': True
        }, status=502)

    estado_en_broker = resultado.orden.estado

    with transaction.atomic():
        actual = OrdenExterna.objects.select_for_update().get(pk=orden.pk)

        _aplicar(actual, resultado.orden)

        actual.refresh_from_db()

        respuesta = _respuesta_orden(actual)

    # pending_cancel significa que el broker recibió la solicitud,
    # pero todavía no confirmó la cancelación.
    if estado_en_broker == 'pending_cancel':
        return JsonResponse(respuesta, status=202)

    return JsonResponse(respuesta, status=200)


def _es_administrador(request):
    roles = request.headers.get('X-Usuario-Roles', '')
    return 'ADMINISTRADOR' in {r.strip() for r in roles.split(',')}


@require_GET
def estado_broker(request):
    """GET /admin/broker/estado (UI-ADM-08): salud de la integración con Alpaca (ext01).

    Solo ADMINISTRADOR (cabeceras de inf01). Nunca devuelve credenciales: solo si están
    configuradas, si el token OAuth2 se obtiene, la latencia y el estado de las colas internas.
    """
    if not _es_administrador(request):
        return JsonResponse({
            'detail': 'Solo un administrador puede ver el estado del broker'
        }, status=403)

    configurado = bool(
        settings.ALPACA_CLIENT_ID
        and settings.ALPACA_CLIENT_SECRET
    )

    conectado, latencia, detalle = False, None, 'credenciales no configuradas'

    if settings.BROKER_CUENTAS_BACKEND == 'falso':
        conectado, latencia, detalle = True, 0, 'broker simulado'

    elif configurado:
        from .broker.alpaca import sondear
        conectado, latencia, detalle = sondear(obtener_broker())

    return JsonResponse({
        'proveedor': 'Alpaca Broker API',
        'entorno': 'sandbox' if 'sandbox' in settings.ALPACA_BASE_URL else 'produccion',
        'backend': settings.BROKER_CUENTAS_BACKEND,
        'credencialesConfiguradas': configurado,
        'conectado': conectado,
        'latenciaMs': latencia,
        'detalle': detalle,
        'cuentas': dict(
            CuentaBroker.objects.values_list('estado').annotate(n=Count('id'))
        ),
        'ordenes': dict(
            OrdenExterna.objects.values_list('estado').annotate(n=Count('id'))
        ),
        'transferenciasPendientes': Transferencia.objects.filter(
            estado=Transferencia.Estado.PENDIENTE
        ).count(),
        'consultadoEn': timezone.now().isoformat(),
    })
