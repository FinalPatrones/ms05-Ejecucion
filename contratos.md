# Contratos — ms05 Ejecución

> **Estado: borrador.** Solo se enuncian los endpoints y eventos que debe tener el servicio. Los esquemas de petición y respuesta, los códigos de error y el versionado se definirán durante el desarrollo.

**Convenciones de rutas**

- Las rutas públicas se exponen como `/api/<ruta>` a través de inf01 (Nginx) y requieren el JWT emitido por ms01.
- `/interno/*` solo existe en la red `backend`; nunca se publica en inf01.

## Endpoints REST

| Método | Ruta | Acceso | Descripción |
|---|---|---|---|
| GET | `/interno/ordenes/{id}/estado-externo` | Interno (ms04) | Estado de la orden en el broker, antes de cancelar. |
| POST | `/interno/ordenes/{id}/cancelar` | Interno (ms04) | Solicita la cancelación en el broker. |
| GET | `/interno/cuentas/{usuarioId}` | Interno | Estado de la cuenta del usuario en el broker. |
| POST | `/admin/conciliacion` | JWT · administrador | Dispara una conciliación manual. |
| GET | `/admin/broker/estado` | JWT · administrador | Salud de la conexión con el broker. |

> En la tabla de enrutamiento de inf01 todavía no hay una ruta pública hacia ms05. Las rutas `/admin/*` de este servicio requieren que se defina una (por ejemplo `/api/ejecucion/admin/...`).

## Eventos publicados (RabbitMQ, con outbox)

| Evento | Canal | Consumidores |
|---|---|---|
| `OrdenEjecutada` | `/critico` → `/soporte` | ms04, ms06, ms08, ms09, ms10 |
| `OrdenEjecucionParcial` | `/critico` → `/soporte` | ms04, ms06, ms08, ms09, ms10 |
| `OrdenRechazada` | `/critico` → `/soporte` | ms04, ms06, ms08, ms09 |
| `CuentaBrokerCreada` | `/critico` → `/soporte` | ms01, ms08 |

## Eventos consumidos (con inbox por `event_id`)

| Evento | Publicador | Efecto en ms05 |
|---|---|---|
| `OrdenLista` | ms04 | Envía la orden al broker. |
| `UsuarioRegistrado` | ms01 | Crea la cuenta del usuario en Alpaca. |

## Integraciones externas

| ID | API | Uso |
|---|---|---|
| ext01 | Alpaca Broker API (sandbox) | Cuentas por usuario, envío y cancelación de órdenes, flujo de eventos de operaciones. |
