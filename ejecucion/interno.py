"""Autenticación servicio a servicio de /interno/* (cabecera X-Internal-Token).

ms04 llama a ms05 por la red backend con un secreto compartido (INTERNAL_TOKEN); inf01 no
publica /interno/*. Como la credencial va en una cabecera y no en una cookie, un sitio
ajeno no puede hacer que el navegador la envíe: el CSRF no aplica a esas peticiones.
"""

import secrets

from django.conf import settings

CABECERA = 'X-Internal-Token'


def token_valido(request):
    """True si la petición trae el INTERNAL_TOKEN configurado (comparación en tiempo constante)."""
    configurado = getattr(settings, 'INTERNAL_TOKEN', '')
    recibido = request.headers.get(CABECERA, '')
    return bool(configurado and recibido and secrets.compare_digest(configurado, recibido))


class CsrfServicioInterno:
    """Va antes de CsrfViewMiddleware, que sigue activo para todo lo demás.

    Solo una petición a /interno/* con el token interno válido se libera del chequeo de
    CSRF. Cualquier otra POST, incluso a /interno/* sin token o con uno inválido, pasa por
    la protección normal de Django.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path.startswith('/interno/') and token_valido(request):
            # Mismo mecanismo que usan el cliente de pruebas de Django y DRF.
            request._dont_enforce_csrf_checks = True  # pylint: disable=protected-access
        return self.get_response(request)
