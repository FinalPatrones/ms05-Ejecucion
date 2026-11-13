# 13-nov · CSRF en /interno/* sin csrf_exempt (PR #7)

**Hallazgo:** SonarCloud rompió la puerta de calidad del PR #7 (*Security Rating D on New Code*, regla S4502) por el `@csrf_exempt` de `POST /interno/ordenes/{id}/cancelar`. Ese decorador apagaba el CSRF de la vista para cualquier petición.

**Decisión:** quitar el decorador. `ejecucion.interno.CsrfServicioInterno` va antes de `CsrfViewMiddleware`, que sigue activo, y libera del chequeo de CSRF solo las peticiones a `/interno/*` que traen un `X-Internal-Token` válido. El CSRF depende de credenciales que el navegador envía solo (cookies); una cabecera personalizada no la puede enviar un sitio ajeno sin el preflight de CORS, y además inf01 no publica `/interno/*`. Sin token, con uno inválido o fuera de `/interno/*`, aplica la protección normal de Django.

**Verificación:** `ejecucion/tests/test_interno.py` usa `Client(enforce_csrf_checks=True)`:
- con el token válido, la petición llega a la vista (404, la orden no existe);
- sin token, con otro token o con `INTERNAL_TOKEN` vacío responde 403;
- el token no libera rutas fuera de `/interno/*`.

`make calidad` pasa con 108 pruebas y 82 % de cobertura, y SonarCloud pasa.
