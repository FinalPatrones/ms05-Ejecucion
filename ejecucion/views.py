from django.conf import settings
from django.db.models import Count
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_GET

from .broker.fabrica import obtener_broker
from .models import CuentaBroker, OrdenExterna, Transferencia


@require_GET
def estado_cuenta(request, usuario_id):
    """GET /interno/cuentas/{usuarioId}: estado de la cuenta del usuario en el broker.

    Solo se expone en la red backend (no se publica en inf01).
    """
    cuenta = CuentaBroker.objects.filter(usuario_id=usuario_id).first()
    if cuenta is None:
        return JsonResponse({'error': 'cuenta no encontrada', 'usuarioId': str(usuario_id)}, status=404)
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
        return JsonResponse({'detail': 'Solo un administrador puede ver el estado del broker'}, status=403)
    configurado = bool(settings.ALPACA_CLIENT_ID and settings.ALPACA_CLIENT_SECRET)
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
        'cuentas': dict(CuentaBroker.objects.values_list('estado').annotate(n=Count('id'))),
        'ordenes': dict(OrdenExterna.objects.values_list('estado').annotate(n=Count('id'))),
        'transferenciasPendientes': Transferencia.objects.filter(estado=Transferencia.Estado.PENDIENTE).count(),
        'consultadoEn': timezone.now().isoformat(),
    })
