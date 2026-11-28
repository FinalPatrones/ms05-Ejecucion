# ms05 — Ejecución

Microservicio de **Acciones UD**, plataforma web de day trading del proyecto final de *Diseño Arquitectural de Software y Patrones* (Universidad Distrital).

| Campo | Valor |
|---|---|
| ID | ms05 |
| Dominio | Trading |
| Lenguaje / framework | Python · Django |
| Almacenamiento | db01 PostgreSQL (`bd_ejecucion`) |
| Externos | ext01 Alpaca Broker API (sandbox) |
| Contratos | [contratos.md](contratos.md) (borrador) |
| Estado | HU-08 (creación de cuentas en el broker) implementada; órdenes pendientes |

## Qué hace

**S6-36 · CU-34/RF-57:** HU-08 CA3 del backlog / HU-05 CA3 de la especificación.
Consume `DatosIdentificacionActualizados` con inbox y registra un trabajo durable en
`actualizacion_identificacion`, sin valores personales. El trabajador consulta a ms01 la versión exacta,
llama al puerto de actualización del bróker y guarda el resultado con su respuesta en outbox en la misma
transacción. El consumidor nunca llama a Alpaca directamente. Los eventos y flujos anteriores se conservan.

- Cliente real vigente: **httpx con OAuth2** (las menciones históricas a `alpaca-py` más abajo son del diseño).
- Lectura interna: `GET /interno/usuarios/{usuarioId}/identificacion/versiones/{versionDatos}` de ms01,
  con `MS01_URL` y `MS01_TIMEOUT_SEGUNDOS`. Nunca se publica esa ruta en el gateway.
- Configuración opcional `ALPACA_CAMPOS_IDENTIFICACION_POR_ESTADO`: objeto JSON con estados de Alpaca y
  listas de nombres de campos de ms01. Sustituye la política candidata completa; un estado omitido o una
  lista vacía bloquea la edición. `{}` bloquea todas. Ausente usa las constantes de
  [identificacion_alpaca.py](ejecucion/infraestructura/identificacion_alpaca.py): ACTIVE/APPROVED solo dirección;
  SUBMITTED, ACTION_REQUIRED, APPROVAL_PENDING y ACCOUNT_UPDATED incluyen identificación y dirección.
  **La política es una hipótesis que el equipo debe verificar en sandbox**, no una garantía de Alpaca.
- Si un campo está bloqueado, se rechaza toda la edición, sin PATCH parcial. No se cambia correo,
  teléfono, declaraciones, contraseñas ni preferencias.
- Reintentos persistentes con espera exponencial para red/timeout, 429 y 5xx. Los 4xx restantes,
  incluido 409 y 401, no se reintentan en este flujo. El 429 respeta también `Retry-After` de Alpaca.
- Sin `alpaca_account_id`, se deriva a la misma preparación de `DatosBrokerActualizados` y se registra
  `POR_APERTURA`. No se hace PATCH: el trabajo espera el resultado del flujo de apertura antes de responder
  a ms01, evitando confirmar datos que aún no aceptó el bróker.
- Respuestas: `CuentaBrokerActualizada { usuarioId, versionDatos }` y
  `ActualizacionBrokerRechazada { usuarioId, versionDatos, motivo }`, ambas con sobre plano v1.

**Puesta en marcha:** aplicar la nueva migración `python manage.py migrate` y reiniciar consumidor y
trabajador. Se reutiliza `python manage.py trabajador`; también procesa las actualizaciones el comando
alternativo `trabajador_cuentas`. No hace falta un proceso adicional ni nuevas librerías.
No se escribieron ni ejecutaron pruebas automáticas para esta tarea.

**Infraestructura pendiente, sin modificar aquí:** en
`inf05-Ansible/roles/bases_datos/defaults/main.yml`, agregar `DatosIdentificacionActualizados` y el evento
anterior faltante `DatosBrokerActualizados` a `inf02_consumidores.critico.ms05`, y agregar
`CuentaBrokerActualizada` y `ActualizacionBrokerRechazada` a `inf02_consumidores.critico.ms01`.
Las colas `ms05.eventos`/`ms01.eventos` y sus DLQ ya están declaradas; la plantilla genera los bindings hacia
`acciones.eventos` usando literalmente esos nombres. Infraestructura debe aplicar su despliegue habitual.
Contrato completo en [contratos.md](contratos.md#s6-36--actualización-de-identificación).

Es la **única pieza del sistema que se comunica con el broker**. Crea las cuentas de los usuarios en Alpaca, envía las órdenes, recibe sus ejecuciones y traduce todo al modelo interno.

- Creación de la cuenta del usuario en Alpaca al recibir `UsuarioRegistrado` y almacenamiento del mapeo usuario–cuenta.
- Envío de órdenes con un identificador de cliente igual al identificador interno (idempotencia ante reintentos).
- Uso de los tipos de orden **nativos** del broker cuando están soportados (limit, stop), en lugar de dispararlos internamente.
- Consumo del flujo de eventos del broker: ejecución parcial, total, rechazo y cancelación.
- Traducción de los estados del broker a los estados internos.
- Cancelación en el broker y consulta de estado para validar cancelaciones.
- Reintentos con espera exponencial respetando el límite de peticiones del broker.
- Conciliación periódica entre las órdenes abiertas internas y las del broker.

## Para qué lo hace

El enunciado pide que los usuarios operen a través de un broker externo. Si varios servicios hablaran con Alpaca, cualquier cambio en su API o en sus estados se propagaría por todo el sistema, y un reintento mal manejado podría duplicar una orden real. ms05 **aísla al broker** detrás de una capa anticorrupción, garantiza que cada orden se envíe una sola vez y mantiene el estado interno alineado con el del broker.

## Cómo lo hace

**Stack previsto**

- Django (modelos, migraciones y admin para el mapeo de cuentas y órdenes).
- **`alpaca-py`**, SDK oficial que incluye Broker API, Trading y streaming de eventos.
- Un proceso trabajador (management command o Celery) que consume `OrdenLista` de RabbitMQ y otro que escucha el flujo de eventos del broker.
- Cliente de RabbitMQ para inf02, vhost `/critico`.

**Puerto `BrokerEjecucion`:** el dominio depende de una interfaz, no de Alpaca. El adaptador real usa `alpaca-py`; en pruebas se usa un broker simulado.

**Idempotencia:** el `client_order_id` enviado a Alpaca es el ID interno de la orden; si se reintenta, Alpaca rechaza el duplicado. Además, un **inbox** por `event_id` evita procesar dos veces el mismo `OrdenLista`.

**Aislamiento de fallos (bulkhead):** si el broker no responde, las órdenes esperan en su cola sin afectar al resto del sistema.

**Publicación de eventos:** outbox transaccional en `bd_ejecucion`.

**Datos**

| Almacén | Contenido |
|---|---|
| db01 · `bd_ejecucion` | mapeo de cuentas, mapeo de órdenes (ID interno ↔ ID externo), registro de llamadas, inbox, outbox |

**Eventos**

- Publica: `OrdenEjecutada`, `OrdenEjecucionParcial`, `OrdenRechazada`, `CuentaBrokerCreada`.
- Consume: `OrdenLista` (ms04), `UsuarioRegistrado` (ms01).

**Principios de diseño**

| Principio | Qué facilita |
|---|---|
| Capa anticorrupción | Ningún otro servicio conoce el modelo ni los estados del broker. |
| Puerto/adaptador | Cambiar de broker o usar uno simulado en pruebas. |
| Idempotencia | Los reintentos no duplican órdenes. |
| Aislamiento de fallos | Una caída del broker no tumba el sistema. |
| Conciliación | Detecta y corrige diferencias entre el sistema y el broker. |

## Eventos confiables: outbox e inbox (S3-03)

ms05 usa dos patrones para publicar y consumir eventos **sin perderlos ni procesarlos
dos veces**. Esta es la plantilla de referencia en Python (Django); la versión Java está
en ms01.

### Por qué

Si ms01 guardara el usuario en PostgreSQL y luego publicara en RabbitMQ en pasos
separados, una caída entre ambos perdería el evento (ms05 nunca crearía la cuenta) o
publicaría un evento de un usuario que no se guardó. El **outbox** resuelve esto
guardando el evento y el cambio en la misma transacción. El costo es que el evento puede
entregarse **más de una vez** ("al menos una vez"), y por eso el consumidor necesita el
**inbox**: si el `event_id` ya se procesó, se ignora.

### Modelos (`ejecucion/models.py`)

| Tabla | Para qué |
|---|---|
| `cuenta_broker` (`CuentaBroker`) | Mapeo usuario ↔ cuenta en Alpaca, estado de su creación y reintentos (HU-08). |
| `inbox` (`EventoInbox`) | El consumidor anota el `event_id` antes de procesar. La llave primaria da la idempotencia. |
| `outbox` (`EventoOutbox`) | Eventos pendientes de publicar; se guardan en la misma transacción que el cambio. |

Las tablas se crean con las migraciones `0001_inicial` (inbox, outbox) y
`0002_cuenta_broker` (`python manage.py migrate`).

### Consumidor — `consumir_eventos`

Management command que consume la cola `ms05.eventos` (vhost `/critico`). Por cada mensaje,
dentro de una transacción:

1. `INSERT` en `inbox`. Si el `event_id` ya estaba, el evento ya se procesó → `ack` y se ignora.
2. Hace el trabajo: para `UsuarioRegistrado`, registra la cuenta como `PENDIENTE`
   (la crea en Alpaca `trabajador_cuentas`, aparte).
3. `commit`.
4. `ack` a RabbitMQ **después** del commit, nunca antes.

Manejo de errores:

- **Transitorio** (RabbitMQ u otro servicio no responde): `nack` con reencolado → se reintenta.
- **Permanente** (mensaje mal formado): `nack` sin reencolar → el mensaje va a la **DLQ**
  (`ms05.eventos.dlq`). Nunca se deja un mensaje reintentándose en bucle infinito.

```bash
python manage.py consumir_eventos
```

En la VPS corre como un contenedor aparte del servidor web (`ms05-consumidor` en el
compose de inf04).

### Publicador — `publicar_outbox`

Management command que, en bucle, lee las filas de `outbox` con `publicado_en IS NULL`
(usando `select_for_update(skip_locked=True)` para que dos réplicas no tomen la misma
fila), las publica en el exchange `acciones.eventos` con el `event_id` como `message_id`,
entrega persistente y *publisher confirms*, y solo al recibir la confirmación marca
`publicado_en`. Si RabbitMQ está caído, las filas esperan y se publican al volver.

```bash
python manage.py publicar_outbox
```

### Ojo con

- El `ack` va **después** del commit en la base, nunca antes.
- No guardar datos sensibles (contraseñas, códigos MFA) en el payload: el outbox y los
  eventos quedan registrados.
- El orden entre réplicas no está garantizado: no diseñar consumidores que dependan de
  recibir los eventos en orden estricto.
- El exchange, la cola y los *bindings* los crea inf05-Ansible; el servicio los usa en
  modo pasivo (no los declara).
- **Limpieza (pendiente):** las filas publicadas del `outbox` se archivan o borran pasados
  N días (por implementar).

## Pendientes

- Crear cuentas por usuario requiere la **Broker API** (sandbox), no la Trading API, que opera una sola cuenta propia.
- **PV-03:** confirmar qué tipos de orden se envían como nativos.

## Ejecución local

Esqueleto generado con `django-admin startproject config .` (Django 6.1.2) y la app `ejecucion`.

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
python manage.py migrate      # crea las tablas (cuenta_broker, inbox, outbox)
python manage.py test         # pruebas (SQLite, sin RabbitMQ ni Alpaca)
python manage.py runserver    # servidor web en http://localhost:8000
python manage.py consumir_eventos     # (en otra terminal) consumidor de eventos
python manage.py trabajador_cuentas   # (en otra terminal) crea las cuentas en Alpaca
python manage.py publicar_outbox      # (en otra terminal) publica el outbox
```

Requiere Python 3.12 o superior.

**Base de datos:** se configura con `DATABASE_URL`. En la VPS llega en `ms05.datos.env`
(db01 PostgreSQL, generado por inf05). En local, sin esa variable, se usa SQLite.

**RabbitMQ:** el consumidor y el publicador leen `RABBITMQ_URL_CRITICO` (o las variables
`RABBITMQ_HOST`, `RABBITMQ_USER`, `RABBITMQ_PASSWORD`, `RABBITMQ_PORT`). Sin RabbitMQ,
`consumir_eventos` reintenta la conexión cada pocos segundos sin caerse.

Sin Alpaca: `BROKER_CUENTAS_BACKEND=falso python manage.py trabajador_cuentas --una-vez`.

### Variables de entorno

| Variable | Uso |
|---|---|
| `DATABASE_URL` | PostgreSQL en db01 (sin ella, SQLite) |
| `RABBITMQ_URL_CRITICO` | URL completa de inf02 (o `RABBITMQ_SCHEME`, `RABBITMQ_HOST`, `RABBITMQ_PORT`, `RABBITMQ_USER`, `RABBITMQ_PASSWORD`, `RABBITMQ_VHOST`) |
| `RABBITMQ_EXCHANGE`, `RABBITMQ_COLA`, `RABBITMQ_PREFETCH` | por defecto `acciones.eventos`, `ms05.eventos` y `10` |
| `ALPACA_BASE_URL` | por defecto `https://broker-api.sandbox.alpaca.markets` |
| `ALPACA_TOKEN_URL`, `ALPACA_CLIENT_ID`, `ALPACA_CLIENT_SECRET` | OAuth2 client credentials del sandbox |
| `BROKER_CUENTAS_BACKEND` | `alpaca` (por defecto) o `falso` |
| `BACKOFF_TOPE_SEGUNDOS` | tope del backoff, por defecto `3600` |
| `DJANGO_ALLOWED_HOSTS` | debe incluir el nombre interno del servicio (p. ej. `ms05`) para que ms01 pueda llamar a `/interno/*` |

## Procesos en el despliegue

La misma imagen corre cuatro procesos; solo cambia el `command` en el compose de inf04:

| Servicio | Comando | Qué hace |
|---|---|---|
| `ms05` | `gunicorn config.wsgi:application --bind 0.0.0.0:8000` (por defecto) | API: `/salud`, `/interno/cuentas/{usuarioId}`, `/interno/transferencias` (estado de depósitos y retiros para ms06). Con `MS05_MIGRAR=1` aplica las migraciones al arrancar. |
| `ms05-consumidor` | `python manage.py consumir_eventos` | Escucha `UsuarioRegistrado` y deja la cuenta `PENDIENTE` (inbox por `eventId`). No llama a Alpaca. |
| `ms05-trabajador` | `python manage.py trabajador_cuentas` | Cada 5 s crea en Alpaca las cuentas pendientes (backoff exponencial, respeta `429` y `Retry-After`) y escribe `CuentaBrokerCreada` en el outbox. |
| `ms05-publicador` | `python manage.py publicar_outbox` | Publica en RabbitMQ los eventos pendientes del outbox. |

## Referencias

- Catálogo de arquitectura, sección 4.2 y sección 8 (ext01).
- [contratos.md](contratos.md)

## Licencia

Software propietario. © 2026 Daniel Mateo Ballesteros Molina, Carlos Alberto Barriga Gamez, Laura Culma y Alejandro Nuñez. Todos los derechos reservados.

No se permite usar, copiar, modificar, distribuir ni desplegar este código sin autorización escrita de los titulares. El docente y los evaluadores de la Universidad Distrital pueden consultarlo y ejecutarlo para revisarlo y calificarlo. Las dependencias de terceros conservan sus propias licencias. Las condiciones completas están en [`LICENSE`](LICENSE).
