# Manual técnico — ms05: Ejecución

## 1. Descripción general

**ms05** es el adaptador de **Acciones UD** hacia el bróker custodio. Traduce operaciones de la plataforma a Alpaca Broker API, conserva su correspondencia externa y comunica resultados mediante eventos.

Gestiona apertura y seguimiento de cuentas, sincronización versionada de identificación, envío y seguimiento de órdenes, cancelación y transferencias de depósitos/retiros. El consumidor recibe solicitudes duraderas; un trabajador realiza las interacciones externas y publica resultados. ms04 gobierna el ciclo de la orden y ms06 el libro de fondos; ms05 conserva el estado de la integración externa.

## 2. Tecnologías y arquitectura interna

| Tecnología | Aplicación |
|---|---|
| Python 3.13 | Runtime de Docker |
| Django 6.1.2 | ORM, migraciones, administración y HTTP |
| Gunicorn | Servidor WSGI; requisito `>=23` |
| PostgreSQL, psycopg, dj-database-url | Persistencia compartida; SQLite por defecto local |
| httpx | Cliente del bróker |
| Pika / RabbitMQ | Consumo con confirmación manual y publicación outbox |
| Decimal | Importes y cantidades sin aritmética binaria de precios |
| Ruff, Pylint, coverage | Calidad y umbral de cobertura del 80 % |

Dependencias de ejecución en [requirements.txt](requirements.txt), herramientas en [requirements-dev.txt](requirements-dev.txt) y configuración en [pyproject.toml](pyproject.toml).

| Ruta | Responsabilidad |
|---|---|
| [config](config) | Django, URLs y configuraciones de pruebas |
| [ejecucion/models.py](ejecucion/models.py) | Cuentas, órdenes, transferencias, trabajos, inbox y outbox |
| [ejecucion/servicios](ejecucion/servicios) | Casos de uso y reconciliación |
| [ejecucion/dominio](ejecucion/dominio) | Contratos de ejecución, estados y resultados |
| [ejecucion/broker](ejecucion/broker), [ejecucion/infraestructura](ejecucion/infraestructura) | Adaptadores reales/simulados, constructores por tipo y traducción de estados |
| [ejecucion/identidad](ejecucion/identidad) | Obtención de datos personales desde ms01 |
| [ejecucion/mensajeria](ejecucion/mensajeria) | Conexión RabbitMQ y sobre de eventos |
| [ejecucion/management/commands](ejecucion/management/commands) | Consumidor, trabajador y tareas operativas |
| [ejecucion/migrations](ejecucion/migrations), [ejecucion/tests](ejecucion/tests) | Esquema y pruebas |
| [pruebas](pruebas), [postman](postman) | Bróker simulado, escenarios de tolerancia y colección HTTP |

El diseño utiliza puertos y adaptadores, traducción de estados externos y construcción de solicitudes por tipo de orden. El inbox registra solicitudes antes de llamar al bróker; el outbox registra resultados junto con sus cambios locales. El trabajo externo queda separado de la recepción del bus.

```mermaid
flowchart LR
    B[RabbitMQ /critico] --> C[Consumidor e inbox]
    C --> D[(PostgreSQL)]
    D --> T[Trabajador]
    T --> A[Alpaca Broker API]
    T --> I[ms01: datos exactos]
    T --> D
    D --> O[Publicador outbox]
    O --> B
    H[HTTP interno y diagnóstico] --> T
```

## 3. Configuración e instalación

### Variables y puertos

| Variable | Predeterminado / función |
|---|---|
| `DATABASE_URL` | SQLite local; PostgreSQL para operación compartida |
| `DJANGO_SECRET_KEY` | Configurar un secreto estable propio; no utilizar el valor de desarrollo incluido en settings |
| `DJANGO_DEBUG`, `DJANGO_ALLOWED_HOSTS` | `1`, `localhost,127.0.0.1`; producción con debug `0` y hosts explícitos |
| `INTERNAL_TOKEN` | Secreto requerido por las rutas internas protegidas |
| `ALPACA_BASE_URL` | `https://broker-api.sandbox.alpaca.markets` |
| `ALPACA_TOKEN_URL` | `https://authx.sandbox.alpaca.markets/v1/oauth2/token` |
| `ALPACA_CLIENT_ID`, `ALPACA_CLIENT_SECRET` | Credenciales OAuth2 del bróker |
| `ALPACA_TIMEOUT_SEGUNDOS` | `10` |
| `BROKER_CUENTAS_BACKEND` | `alpaca`; alternativa `falso` |
| `BROKER_EJECUCION_BACKEND` | Vacío hereda configuración; admite `real`/`alpaca`, `simulado`/`falso` |
| `BACKOFF_TOPE_SEGUNDOS` | `3600` |
| `ORDENES_INTENTOS_MAXIMOS` | `5` |
| `ORDENES_ESPERA_CUENTA_SEGUNDOS` | `900` |
| `MS01_URL`, `MS01_TIMEOUT_SEGUNDOS` | `http://ms01:8080`, `5` |
| `ALPACA_CAMPOS_IDENTIFICACION_POR_ESTADO` | JSON de campos editables según estado; `{}` bloquea todos |
| `ALPACA_ACH_TITULAR`, `ALPACA_ACH_CUENTA`, `ALPACA_ACH_RUTA` | Configuración de relación ACH del sandbox; suministrar mediante entorno |
| `RABBITMQ_URL_CRITICO` | URL completa con prioridad sobre variables separadas |
| `RABBITMQ_SCHEME`, `RABBITMQ_HOST`, `RABBITMQ_PORT` | `amqp`, `localhost`, `5672` |
| `RABBITMQ_USER`, `RABBITMQ_PASSWORD`, `RABBITMQ_VHOST` | Usuario `ms05`, contraseña vacía, `critico` |
| `RABBITMQ_EXCHANGE`, `RABBITMQ_COLA`, `RABBITMQ_PREFETCH` | `acciones.eventos`, `ms05.eventos`, `10` |
| `MS05_MIGRAR` | Entrypoint: `1` aplica migraciones; por defecto no las aplica |
| `LOG_LEVEL` | `INFO` |

HTTP usa 8000 en la imagen y `runserver`; CD verifica el puerto 8105 del host. PostgreSQL y RabbitMQ se localizan mediante sus URL. La topología de mensajería y los permisos deben existir previamente: el servicio no los crea.

### Local

Desde la raíz, con Python 3.13 y dependencias del entorno disponibles:

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
$env:BROKER_CUENTAS_BACKEND = 'falso'
$env:DJANGO_SECRET_KEY = $env:MS05_LOCAL_DJANGO_SECRET
$env:INTERNAL_TOKEN = $env:MS05_LOCAL_INTERNAL_TOKEN
python manage.py migrate
python manage.py runserver 127.0.0.1:8000
```

En terminales con la misma configuración y base compartida:

```powershell
python manage.py consumir_eventos
python manage.py trabajador --intervalo 1

# Una vuelta sin publicación AMQP, útil para inspección local
python manage.py trabajador --una-vez --sin-rabbit
```

También existen `trabajador_cuentas` y `publicar_outbox` para tareas separadas. El trabajador general ya publica outbox; preparar el despliegue según los procesos elegidos. Con SQLite local cada proceso debe acceder al mismo archivo; PostgreSQL es la base de operación concurrente.

### Docker

La imagen [Dockerfile](Dockerfile) usa Python 3.13 slim y usuario UID 1001. Gunicorn inicia dos workers. El [entrypoint](docker-entrypoint.sh) permite que solo el proceso web aplique migraciones.

```powershell
docker build -t acciones-ud/ms05:local .
docker run -d --name ms05 -p 127.0.0.1:8105:8000 --env-file <archivo-env-seguro> -e MS05_MIGRAR=1 acciones-ud/ms05:local
docker run -d --name ms05-consumidor --env-file <archivo-env-seguro> acciones-ud/ms05:local python manage.py consumir_eventos
docker run -d --name ms05-trabajador --env-file <archivo-env-seguro> acciones-ud/ms05:local python manage.py trabajador
```

Los tres procesos necesitan PostgreSQL compartido y dependencias accesibles desde sus contenedores. Usar DNS de red Docker o `host.docker.internal` en Docker Desktop; `localhost` identifica el propio contenedor. El Compose lo administra inf04.

## 4. Funcionamiento y persistencia

**Cuentas.** `UsuarioRegistrado` registra trabajo pendiente. El trabajador obtiene datos del usuario desde ms01, solicita apertura y conserva cuenta externa y estado informado por Alpaca. Distingue resultado aceptado, rechazo y fallo reintentable; los intentos usan backoff exponencial limitado. `DatosBrokerActualizados` permite reprocesar correcciones de apertura. Los datos personales temporales de registro se eliminan al quedar creada la cuenta.

**Identificación versionada.** El evento registra identificador, versión, origen y nombres de campos. El trabajador obtiene la instantánea exacta de ms01 y aplica los campos permitidos al estado de cuenta. Los trabajos pueden quedar `PENDIENTE`, `POR_APERTURA`, `SINCRONIZADO`, `RECHAZADO` u `OBSOLETA`. Las versiones posteriores invalidan trabajos antiguos; las correcciones sin cuenta se coordinan con la apertura. La tabla del trabajo no almacena valores personales.

**Órdenes.** `OrdenLista` registra una orden por enviar, con reserva, propietario y posible comisionista. El identificador de ms04 se utiliza como `client_order_id` para evitar nuevos envíos lógicos al reintentar. El trabajador espera cuenta operativa, envía y consulta órdenes abiertas. Los constructores admiten MARKET, LIMIT y ventas STOP_LOSS/TAKE_PROFIT; traducen Take Profit a la solicitud límite correspondiente. Se validan coherencia de precios y lado antes del envío.

Las ejecuciones se obtienen por seguimiento del estado externo. La cantidad y valor acumulados previamente informados permiten publicar únicamente el incremento de cada ejecución parcial. El rechazo de envío se distingue del rechazo del bróker.

**Cancelación.** Se persiste `cancelacion_solicitada` antes de contactar al bróker. Un error temporal conserva esa marca para reconciliación; un rechazo confirmado la limpia. Se devuelve `202` si está pendiente y `200` cuando se obtiene el estado suficiente. El seguimiento puede publicar confirmación asíncrona para ms04.

**Transferencias.** Los eventos de fondos se registran por `movimientoId`, se envían como transferencia de entrada/salida y se siguen hasta liquidación o rechazo. Un rechazo genera `TransferenciaRechazada` para compensación en ms06; la marca de publicación evita dejar rechazos sin aviso. El efectivo retirable consulta las retenciones reales del custodio.

| Tabla | Contenido |
|---|---|
| `cuenta_broker` | Usuario ↔ cuenta externa, estado, intentos y datos temporales de apertura |
| `orden_externa` | Orden interna/externa, tipo, reserva, precios, acumulados, cancelación e intentos |
| `transferencia` | Movimiento interno, dirección, monto, estado externo y compensación |
| `actualizacion_identificacion` | Trabajo versionado, campos, estado y resultado |
| `inbox`, `outbox` | Deduplicación y publicación confiable |

Los identificadores de usuario, orden y movimiento tienen restricciones de unicidad según su agregado. Django aplica las migraciones de [ejecucion/migrations](ejecucion/migrations). Los bloqueos de fila y `skip_locked` coordinan el procesamiento concurrente.

## 5. Comunicación e integraciones

### HTTP

| Método | Ruta | Acceso y finalidad |
|---|---|---|
| GET | `/salud` | Salud básica del proceso |
| GET | `/interno/cuentas/{usuarioId}` | Token interno; mapeo y estado de cuenta |
| GET | `/interno/ordenes/{ordenId}/estado-externo` | Token interno; consulta y sincronización de estado externo |
| POST | `/interno/ordenes/{ordenId}/cancelar` | Token interno; cancelación de orden o remanente |
| GET | `/interno/transferencias?movimiento_id=...` | Red backend, sin token; de uno a cincuenta UUID |
| GET | `/interno/cuentas/{usuarioId}/retirable` | Red backend, sin token; efectivo retirable y liberación |
| GET | `/admin/broker/estado` | Rol ADMINISTRADOR recibido del gateway; diagnóstico de integración |
| Navegador | `/admin/` | Administración con usuarios y sesiones Django |

El contrato escrito está en [contratos.md](contratos.md); las rutas se verifican en [ejecucion/urls.py](ejecucion/urls.py). La respuesta retirable es cero si no hay cuenta activa y puede ser `null` si el adaptador simulado no informa ese valor.

### Eventos

| Dirección | Tipos |
|---|---|
| Consume | `UsuarioRegistrado`, `DatosBrokerActualizados`, `DatosIdentificacionActualizados` |
| Consume | `OrdenLista`, `FondosDepositados`, `FondosRetirados` |
| Publica | `CuentaBrokerCreada`, `CuentaBrokerActualizada`, `ActualizacionBrokerRechazada` |
| Publica | `OrdenEjecucionParcial`, `OrdenEjecutada`, `OrdenRechazada`, `CancelacionBrokerConfirmada` |
| Publica | `TransferenciaRechazada` |

La cola es `ms05.eventos`, exchange `acciones.eventos`, vhost `/critico` por defecto. Los sobres incluyen identidad, tipo, versión, productor e instante. La routing key es el tipo; `message_id` conserva el identificador y el mensaje es persistente. Las integraciones HTTP principales son Alpaca y ms01, incluida la consulta de identificación por versión. El bus conecta a ms01, ms04 y ms06 con sus resultados.

## 6. Seguridad y tolerancia a fallos

Las rutas protegidas comparan `X-Internal-Token` con el secreto configurado mediante comparación de tiempo constante. Un token vacío no autoriza. El middleware omite CSRF únicamente para `/interno/` con token válido; el resto conserva el middleware Django. Las consultas de transferencias/retirable no exigen token y requieren aislamiento backend. La ruta administrativa confía en `X-Usuario-Roles` del gateway; no valida JWT localmente.

Configurar `DJANGO_SECRET_KEY`, debug desactivado y hosts explícitos en producción. Inyectar credenciales OAuth2 y conexiones por el mecanismo seguro del entorno. No registrar documentos, direcciones ni tokens en logs; la tabla de apertura puede contener datos personales temporales y requiere controles de acceso y respaldo acordes.

El consumidor confirma **después** del commit. Mensajes inválidos se rechazan sin reencolar; errores transitorios esperan cinco segundos y se reencolan. La reconexión AMQP espera cinco segundos. Los tipos sin manejador se confirman e ignoran.

El publicador toma hasta cien filas con bloqueo `SKIP LOCKED`, usa `mandatory` y confirmaciones y marca publicación en transacción. La entrega es **al menos una vez**; los consumidores deben deduplicar. Si el bus cae, el trabajador continúa las tareas del custodio y los eventos quedan en PostgreSQL. Un fallo en una tarea no detiene las otras tareas de la vuelta.

Las respuestas HTTP utilizan JSON con `detail` o `error` según la ruta; no hay un formato Problem Details global. Se distinguen `400`, `401`, `403`, `404`, `409`, `502`, `503` y cancelación `202`.

## 7. Pruebas, operación y mantenimiento

```powershell
python -m compileall -q config ejecucion
python -m ruff check .
python -m pylint config ejecucion --ignore=tests,migrations
python -m coverage run manage.py test
python -m coverage report
```

[Makefile](Makefile) agrupa estos comandos en `make calidad`, `make lint` y `make pruebas`; cobertura mínima del 80 % para la aplicación, excluyendo pruebas y migraciones. La colección de [postman](postman) se ejecuta con `make integracion MS05_URL=http://localhost:8105` contra un entorno preparado. Las pruebas cubren adaptadores, cuentas, órdenes, fondos, cancelación, identificación, inbox/outbox y escenarios de tolerancia.

El workflow de calidad usa Python 3.13 y el lock de desarrollo; CD construye la imagen y recrea web, consumidor y trabajador, comprobando `/salud` en el puerto 8105. Ese endpoint responde un JSON fijo y no acredita salud del consumidor ni del custodio. `/admin/broker/estado` aporta conectividad, latencia y conteos; supervisar también trabajos reintentables, outbox, cola y DLQ.

```powershell
curl.exe -f http://localhost:8105/salud
docker logs --tail 100 ms05-trabajador
docker logs --tail 100 ms05-consumidor
python manage.py compensar_transferencias
# Tras revisar los rechazos, para registrar su compensación en outbox:
python manage.py compensar_transferencias --aplicar
```

| Síntoma | Diagnóstico |
|---|---|
| Interno devuelve 401 o POST 403 | Revisar token compartido; una petición sin token válido conserva CSRF |
| Cuenta no progresa | Revisar datos ms01, estado del custodio, siguiente intento y backoff |
| Orden no se envía | Verificar cuenta activa, espera máxima, tipo/precios y credenciales |
| Cancelación no confirmada | Revisar marca local y seguimiento externo; no asumir que un timeout impidió la solicitud |
| Transferencia rechazada | Revisar causa y evento compensatorio, sin repetir el crédito manualmente |
| Outbox aumenta | Revisar exchange, bindings, permisos, confirmaciones y trabajador/publicador |
| Salud OK sin ejecuciones | Verificar procesos auxiliares y conectividad externa |

Respaldar cuentas, órdenes, transferencias, trabajos e identidades de eventos conjuntamente. Preservar identificadores al reconciliar con el custodio para no duplicar operaciones. Las correcciones contables se coordinan mediante eventos de compensación. Cambiar esquema con nuevas migraciones y validar contratos con ms01, ms04 y ms06.

Manual elaborado mediante inspección documental y de código; no se ejecutaron instalaciones, migraciones ni pruebas.
