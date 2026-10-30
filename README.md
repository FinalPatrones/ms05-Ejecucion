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

## Pendientes

- Crear cuentas por usuario requiere la **Broker API** (sandbox), no la Trading API, que opera una sola cuenta propia.
- **PV-03:** confirmar qué tipos de orden se envían como nativos.

## Ejecución local

Esqueleto generado con `django-admin startproject config .` (Django 6.1.2) y la app `ejecucion`.

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
python manage.py test        # pruebas (SQLite, sin RabbitMQ ni Alpaca)
python manage.py runserver   # levanta el servicio en http://localhost:8000
```

Requiere Python 3.12 o superior. Sin `DB_HOST` usa SQLite; con `DB_HOST` usa PostgreSQL (`bd_ejecucion`).

Con las credenciales reales (Infisical, carpeta `/ms05`):

```bash
infisical run --env prod --path /ms05 -- python manage.py migrate
infisical run --env prod --path /ms05 -- python manage.py consumir_eventos
infisical run --env prod --path /ms05 -- python manage.py trabajador_cuentas
```

Sin Alpaca: `BROKER_CUENTAS_BACKEND=falso python manage.py trabajador_cuentas --una-vez --sin-outbox`.

### Variables de entorno

| Variable | Uso |
|---|---|
| `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD` | PostgreSQL en db01 |
| `RABBITMQ_URL` | p. ej. `amqp://usuario:clave@inf02:5672/%2Fcritico` |
| `RABBITMQ_EXCHANGE`, `RABBITMQ_COLA_MS05` | por defecto `eventos` y `ms05.eventos` |
| `ALPACA_BASE_URL` | por defecto `https://broker-api.sandbox.alpaca.markets` |
| `ALPACA_TOKEN_URL`, `ALPACA_CLIENT_ID`, `ALPACA_CLIENT_SECRET` | OAuth2 client credentials del sandbox |
| `BROKER_CUENTAS_BACKEND` | `alpaca` (por defecto) o `falso` |
| `BACKOFF_TOPE_SEGUNDOS` | tope del backoff, por defecto `3600` |
| `DJANGO_ALLOWED_HOSTS` | debe incluir el nombre interno del servicio (p. ej. `ms05`) para que ms01 pueda llamar a `/interno/*` |

## Procesos en el despliegue

La misma imagen corre tres procesos; solo cambia el `command` en el compose de inf04:

| Servicio | Comando | Qué hace |
|---|---|---|
| `ms05` | `gunicorn config.wsgi:application --bind 0.0.0.0:8000` (por defecto) | API: `/salud`, `/interno/cuentas/{usuarioId}` |
| `ms05-consumidor` | `python manage.py consumir_eventos` | Escucha `UsuarioRegistrado` y deja la cuenta `PENDIENTE` (inbox por `eventId`). No llama a Alpaca. |
| `ms05-trabajador` | `python manage.py trabajador_cuentas` | Cada 5 s crea en Alpaca las cuentas pendientes (backoff exponencial, respeta `429` y `Retry-After`) y publica el outbox (`CuentaBrokerCreada`). |

Antes de arrancarlos hay que ejecutar `python manage.py migrate`.

## Referencias

- Catálogo de arquitectura, sección 4.2 y sección 8 (ext01).
- [contratos.md](contratos.md)
