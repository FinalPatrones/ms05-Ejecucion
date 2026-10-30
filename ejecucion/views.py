from django.http import JsonResponse
from django.views.decorators.http import require_GET

from .models import CuentaBroker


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
