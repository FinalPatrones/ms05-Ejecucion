# Mock HTTP de Alpaca — AUD-186, exclusivo de QA

La fase 3 (cliente real de ms05 conectado al mock) se ejecuta por separado:
[pruebas de tolerancia y defectos conocidos](../../docs/pruebas/AUD-186.md).

Servidor independiente con `ThreadingHTTPServer` y biblioteca estándar. No importa Django,
no llama a servicios externos y no necesita paquetes adicionales. Las pruebas validan este
mock: **no demuestran todavía la tolerancia a fallos de ms05**.

## Inicio en Ubuntu/WSL

Desde la raíz de `ms05-Ejecucion`, con Python 3.13 (la versión del CI):

```bash
python3 -m pruebas.alpaca_mock.servidor --host 127.0.0.1 --puerto 8765
```

El host predeterminado es `127.0.0.1`. `--host` y `--puerto` permiten una futura ejecución
en contenedor; no publique este servidor en Internet. No tiene autenticación real ni TLS.
Use exclusivamente identificadores y datos ficticios. Ctrl+C termina el servidor.

`--registro /tmp/alpaca-qa/llamadas.jsonl` cambia el destino de evidencias. Por defecto es
`pruebas/alpaca_mock/evidencias/llamadas.jsonl`, ignorado por Git. Si elige otro destino,
manténgalo fuera del repositorio o agréguelo a sus exclusiones antes de generar evidencias.

## Contrato simulado

Las rutas de órdenes/cuentas reproducen las construidas por
[el cliente existente](../../ejecucion/broker/alpaca.py); no son `/v2/orders` de Trading API.

| Método | Ruta | Comportamiento |
|---|---|---|
| POST | `/v1/oauth2/token` | Token ficticio local; consume el formulario sin guardar credenciales. |
| POST | `/v1/accounts` | Requiere `contact.email_address` ficticio; crea cuenta `ACTIVE`, HTTP 201. |
| GET | `/v1/accounts` | Lista cuentas; `?query=correo` realiza búsqueda exacta sin distinguir mayúsculas. |
| GET | `/v1/accounts/{cuenta}` | Cuenta o HTTP 404. |
| POST | `/v1/trading/accounts/{cuenta}/orders` | Acepta HTTP 200, sin ejecutar. |
| GET | `/v1/trading/accounts/{cuenta}/orders:by_client_order_id?client_order_id=...` | Recupera la orden existente. |
| GET | `/v1/trading/accounts/{cuenta}/orders/{id}` | Estado externo actual. |
| GET | `/v1/trading/accounts/{cuenta}/orders?status=all` | Lista por cuenta; `open` predeterminado, también `closed`. |
| DELETE | `/v1/trading/accounts/{cuenta}/orders/{id}` | Cancela inmediatamente, HTTP 204; una llena devuelve 422. |

`client_order_id` es obligatorio (1 a 64 caracteres): nunca se inventa uno. Una clave repetida
en la misma cuenta devuelve 422 con `message: client_order_id must be unique`, compatible
con la recuperación del cliente actual. Otra cuenta puede utilizar la misma clave. El ID
externo UUID permanece estable. Un candado protege creación, búsqueda y deduplicación concurrente.

Se aceptan `market`, `limit` (requiere `limit_price`) y `stop` (requiere `stop_price`),
`buy`/`sell`, `time_in_force: day` y cantidades positivas como cadenas decimales.
La aceptación devuelve `status: accepted`, `filled_qty: "0"`, `filled_avg_price: null`.
Consultar una orden nunca provoca ejecuciones automáticas.

## Controles y modos, sin reiniciar procesos

| Método | Endpoint de control | Función |
|---|---|---|
| GET/POST | `/__control/configuracion` | Consultar políticas o actualizar una operación. |
| GET | `/__control/llamadas` | Historial JSON, incluidas solicitudes en curso. |
| GET | `/__control/ordenes` | Todas las órdenes almacenadas. |
| POST | `/__control/ejecucion` | Aplicar cantidad acumulada y precio promedio acumulado. |
| POST | `/__control/reiniciar` | Borrar cuentas, órdenes, políticas e historial en memoria. |

Operaciones independientes: `autenticacion`, `cuentas`, `crear_orden`, `consultar_orden`
(incluye listado y búsqueda por clave) y `cancelar_orden`. Los controles no reciben fallos
simulados. Las esperas ocurren fuera del candado; otros hilos pueden atender controles.

Cada POST de configuración exige `operacion`. Los campos omitidos conservan su valor anterior:

| Campo | Predeterminado | Significado |
|---|---|---|
| `modo` | `ok` | Uno de los modos siguientes. |
| `latencia` | `0.1` | Segundos para `lento`. |
| `timeout` | `11.0` | Segundos para `timeout`; configurar por encima del timeout del cliente. |
| `retry_after` | `3` | Segundos del encabezado `Retry-After`. |
| `veces` | `null` | Aplicaciones ilimitadas; entero N consume N solicitudes y después aplica `ok`. |

- `ok`: respuesta normal.
- `caido_503` / `caido_500`: error sin crear órdenes.
- `timeout`: espera y responde 504 sin crear órdenes, incluso si el cliente ya se desconectó.
- `lento`: espera y ejecuta la operación normal.
- `rate_limit`: 429 con `Retry-After`, sin crear órdenes.
- `aceptada_respuesta_perdida`: exclusivo de `crear_orden`; almacena y cierra la conexión
  sin respuesta HTTP. Los duplicados posteriores devuelven 422 incluso si sigue activo este modo.

El contador `veces` cuenta solicitudes de la operación, no órdenes creadas; se reserva
atómicamente al recibirlas. Restablézcalo a `null` para volver a aplicación ilimitada.

```bash
curl -s http://127.0.0.1:8765/__control/configuracion
curl -s -X POST http://127.0.0.1:8765/__control/configuracion \
  -H 'Content-Type: application/json' \
  -d '{"operacion":"crear_orden","modo":"caido_503","veces":null}'
curl -s -X POST http://127.0.0.1:8765/__control/configuracion \
  -H 'Content-Type: application/json' \
  -d '{"operacion":"crear_orden","modo":"rate_limit","retry_after":17}'
curl -s -X POST http://127.0.0.1:8765/__control/configuracion \
  -H 'Content-Type: application/json' \
  -d '{"operacion":"consultar_orden","modo":"timeout","timeout":11}'
curl -s -X POST http://127.0.0.1:8765/__control/configuracion \
  -H 'Content-Type: application/json' \
  -d '{"operacion":"crear_orden","modo":"aceptada_respuesta_perdida","veces":1}'
curl -s http://127.0.0.1:8765/__control/llamadas
curl -s http://127.0.0.1:8765/__control/ordenes
```

## Comprobación manual completa

En otra terminal WSL, desde la misma raíz. `CUENTA` y `ORDEN` toman los UUID mostrados
por las respuestas anteriores; sustitúyalos sin corchetes. No requiere herramientas JSON.

```bash
curl -s -X POST http://127.0.0.1:8765/__control/reiniciar
curl -s -X POST http://127.0.0.1:8765/v1/oauth2/token \
  -d 'grant_type=client_credentials&client_id=qa-ficticio&client_secret=qa-ficticio'
curl -s -X POST http://127.0.0.1:8765/v1/accounts \
  -H 'Content-Type: application/json' -d '{"contact":{"email_address":"qa@example.com"}}'
CUENTA=UUID_DEVUELTO_POR_CUENTAS
curl -s -X POST "http://127.0.0.1:8765/v1/trading/accounts/$CUENTA/orders" \
  -H 'Content-Type: application/json' \
  -d '{"client_order_id":"qa-orden-1","symbol":"AAPL","qty":"10","side":"buy","type":"limit","time_in_force":"day","limit_price":"228.5"}'
ORDEN=UUID_DEVUELTO_POR_ORDENES
curl -s "http://127.0.0.1:8765/v1/trading/accounts/$CUENTA/orders:by_client_order_id?client_order_id=qa-orden-1"
curl -s "http://127.0.0.1:8765/v1/trading/accounts/$CUENTA/orders?status=all"
curl -s -X POST http://127.0.0.1:8765/__control/ejecucion \
  -H 'Content-Type: application/json' \
  -d "{\"cuenta_id\":\"$CUENTA\",\"order_id\":\"$ORDEN\",\"filled_qty\":\"4\",\"filled_avg_price\":\"228.41\"}"
curl -s -X POST http://127.0.0.1:8765/__control/ejecucion \
  -H 'Content-Type: application/json' \
  -d "{\"cuenta_id\":\"$CUENTA\",\"order_id\":\"$ORDEN\",\"filled_qty\":\"10\",\"filled_avg_price\":\"228.41\"}"
curl -s http://127.0.0.1:8765/__control/llamadas
```

Para probar timeout configure `timeout: 1` y use `curl --max-time 0.1` al enviar una orden.
Para respuesta perdida, configure `veces: 1`: curl reportará conexión vacía; repita el mismo
POST y compruebe 422 y recuperación por `client_order_id`.

## Pruebas y calidad

Desde `ms05-Ejecucion` (no hace falta iniciar el servidor manualmente):

```bash
python3 -m unittest ejecucion.tests.test_alpaca_mock -v
python3 -m ruff check pruebas/alpaca_mock/servidor.py ejecucion/tests/test_alpaca_mock.py
```

Las pruebas usan `127.0.0.1`, puerto `0` asignado por el sistema, tiempos pequeños y
archivos temporales. No usan cuentas reales, BD, pytest ni servicios externos.

## Evidencias y límites

Cada petición GET/POST/DELETE genera una fila final JSONL con `timestamp_utc`, `metodo`,
`ruta` sin query, `modo`, `cuenta_id`, `client_order_id`, `codigo_http`, `resultado`,
`duracion_ms`, `creada` y `ya_existia`. El historial en memoria incluye las solicitudes
en curso con duración/código pendientes. Una respuesta perdida tiene código nulo.
Los controles también se registran; la consulta del historial se incluye a sí misma.
No se registran cuerpos, tokens ni cabeceras; las cuentas conservan solo UUID, estado
y hash de correo para buscar duplicados. Utilice exclusivamente datos ficticios,
incluidos rutas, símbolos e identificadores. JSONL se añade al archivo; reiniciar el
escenario no borra evidencias del disco. Use un archivo nuevo para separar ejecuciones.

- Estado e historial son en memoria: se pierden al reiniciar el proceso. JSONL no restaura órdenes.
- Reiniciar invalida escrituras de solicitudes lentas anteriores (409); una solicitud ya
  en timeout termina sin efectos. Los registros en disco de peticiones en curso pueden terminar después.
- OAuth2 siempre entrega el mismo token ficticio; no valida credenciales ni exige Bearer.
- No simula permisos, KYC, poder de compra, horarios, comisiones, ACH, PATCH de cuentas,
  streaming, paginación ni toda la API de Alpaca. Las rutas no soportadas devuelven 404.
- Listar órdenes es una herramienta para escenarios futuros; no implementa conciliación de ms05.
- Las ejecuciones son acumuladas y controladas; deben ser positivas, no decrecer ni superar `qty`.
  No admite fills tardíos tras cancelación ni modelo bursátil completo.
- Sin límites de historial o hilos para carga masiva: destinado a QA académico local.
- No se incluye configuración de ms05, Compose, pruebas de integración ni correcciones de negocio.
