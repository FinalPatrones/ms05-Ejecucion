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
| `CuentaBrokerCreada` | `/critico` → `/soporte` | ms01, ms08 (desde el 12-nov también con `estado: REJECTED`) |
| `TransferenciaRechazada` (E33, 9-nov) | `/critico` → `/soporte` | ms06 (revierte el movimiento), ms08, ms09. Desde el 12-nov también cuando Alpaca devuelve, rechaza o cancela una transferencia ya aceptada (`codigo` `RETURNED`, `REJECTED`, `CANCELED`). |

## Eventos consumidos (con inbox por `event_id`)

| Evento | Publicador | Efecto en ms05 |
|---|---|---|
| `OrdenLista` | ms04 | Envía la orden al broker (MARKET/LIMIT, `client_order_id` = `ordenId`). |
| `FondosDepositados` / `FondosRetirados` | ms06 | Transferencia ACH a la cuenta del usuario en Alpaca (sandbox). Si Alpaca la rechaza o la cuenta está RECHAZADA, la deja RECHAZADA y publica `TransferenciaRechazada`; las fallas temporales se reintentan. |
| `UsuarioRegistrado` | ms01 | Crea la cuenta del usuario en Alpaca. |
| `DatosBrokerActualizados` (E34, 12-nov) | ms01 | El usuario corrigió sus datos: una cuenta RECHAZADA o PENDIENTE vuelve a PENDIENTE, sin datos guardados, y se reintenta con los que ms01 tenga ahora. Una cuenta ACTIVA no cambia. |

## Detalle: creación de cuentas en el broker (HU-08)

### Sobre de los eventos

Exchange `eventos` (tipo `topic`, durable) en el vhost `/critico`; la routing key es el `tipo`. Cola de ms05: `ms05.eventos`.

```json
{
  "eventId": "uuid",
  "tipo": "UsuarioRegistrado",
  "version": 1,
  "ocurridoEn": "2026-10-29T12:00:00+00:00",
  "productor": "ms01",
  "datos": { }
}
```

> Formato propio mientras no exista la plantilla común (S3-03). Solo `ejecucion/mensajeria/sobre.py` lo conoce.

### `UsuarioRegistrado` (consumido): `datos` esperado

| Campo | Obligatorio | Uso en Alpaca |
|---|---|---|
| `usuarioId` (UUID) | sí | mapeo interno |
| `correo`, `telefono` | sí | `contact.email_address`, `contact.phone_number` |
| `nombres`, `apellidos` | sí | `identity.given_name`, `identity.family_name` |
| `fechaNacimiento` (`AAAA-MM-DD`) | sí | `identity.date_of_birth` |
| `documento.numero`, `documento.tipo` | número sí; tipo opcional (`NOT_SPECIFIED`) | `identity.tax_id`, `identity.tax_id_type` |
| `paisCiudadania` (ISO 3166 alfa-3) | sí | `identity.country_of_citizenship` |
| `paisNacimiento`, `paisResidenciaFiscal` | no (por defecto `paisCiudadania`) | `identity.country_of_*` |
| `direccion.lineas[]`, `ciudad`, `codigoPostal`, `pais`, `estado` | sí, salvo `estado` | `contact.*` |
| `fuenteFondos[]` | no (`employment_income`) | `identity.funding_source` |
| `acuerdos[]`: `tipo`, `firmadoEn`, `ip` | sí (al menos `customer_agreement`) | `agreements[]` |
| `divulgaciones`: `esPersonaDeControl`, `afiliadoBolsaOFinra`, `expuestoPoliticamente`, `familiarExpuesto` | no (falso) | `disclosures` |

Si falta un dato obligatorio, la cuenta queda `RECHAZADA` con el motivo `falta el dato obligatorio: <campo>`. ms05 borra estos datos cuando la cuenta queda creada.

### `CuentaBrokerCreada` (publicado): `datos`

```json
{ "usuarioId": "uuid", "cuentaExternaId": "uuid", "estado": "SUBMITTED", "motivo": null }
```

`estado` es el que devolvió Alpaca (`SUBMITTED`, `APPROVED`, `ACTIVE`...). La cuenta puede tardar en aprobarse.

**Rechazo (12-nov).** Si Alpaca rechaza los datos, se publica el mismo evento con `estado: REJECTED`, sin cuenta:

```json
{ "usuarioId": "uuid", "cuentaExternaId": null, "estado": "REJECTED",
  "motivo": "state must contain only alphanumeric and space ASCII characters",
  "campos": ["direccion.departamento"], "interno": false }
```

- `campos`: campos del formulario de ms01 que Alpaca objetó (`nombre`, `apellido`, `fechaNacimiento`, `numeroDocumento`, `paisCiudadania`, `paisNacimiento`, `paisResidenciaFiscal`, `correo`, `telefono`, `direccion.linea`, `direccion.ciudad`, `direccion.departamento`, `direccion.codigoPostal`, `direccion.pais`). Puede venir vacío si el mensaje no nombra ninguno.
- `interno`: `true` si el rechazo no depende del usuario (acuerdos o fuentes de fondos mal mapeados): el aviso le dice que el equipo lo revisa en lugar de pedirle corregir.

### `GET /interno/cuentas/{usuarioId}`

`200`:

```json
{
  "usuarioId": "uuid",
  "estado": "PENDIENTE | ACTIVA | RECHAZADA",
  "estadoBroker": "SUBMITTED | null",
  "alpacaAccountId": "uuid | null",
  "intentos": 0,
  "motivo": "solo cuando estado = RECHAZADA",
  "actualizadoEn": "2026-10-29T12:00:00+00:00"
}
```

`404` si ms05 aún no recibió el `UsuarioRegistrado` de ese usuario.

| Estado | Significado |
|---|---|
| `PENDIENTE` | Pendiente de cuenta en custodio; se reintenta con espera exponencial (2, 4, 8... s, máximo 1 h). |
| `ACTIVA` | La cuenta existe en Alpaca. |
| `RECHAZADA` | Alpaca rechazó los datos; el usuario debe corregirlos. No se reintenta. |

## Integraciones externas

| ID | API | Uso |
|---|---|---|
| ext01 | Alpaca Broker API (sandbox) | Cuentas por usuario, envío y cancelación de órdenes, flujo de eventos de operaciones. |

## Detalle: órdenes y ejecuciones (S4-07, 5-nov)

Sobre **plano** (contratos de eventos §1.2). Campos de `OrdenEjecutada` / `OrdenEjecucionParcial`:
`ordenId`, `usuarioId`, `comisionistaId`, `mercadoCodigo`, `ticker`, `lado`, `tipoOrden`,
`cantidad`, `moneda`, `reservaId`, `ejecucionId` (`<orden Alpaca>:<acumulada>`),
`cantidadEjecutada` (esta porción), `precioEjecucion` (de esta porción), `cantidadAcumulada`,
`cantidadPendiente`, `ejecutadaEn`, `ordenExternaId`.

`OrdenRechazada`: los comunes más `origen` (`BROKER` | `ENVIO`), `codigo` (HTTP o estado de
Alpaca: `canceled`, `expired`, `rejected`…), `motivo` y `cantidadEjecutada` (lo ejecutado antes).

`CuentaBrokerCreada`: `usuarioId`, `cuentaExternaId`, `estado` (de Alpaca), `motivo`.
