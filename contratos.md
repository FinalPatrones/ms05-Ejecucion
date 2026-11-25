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
| GET | `/interno/cuentas/{usuarioId}/retirable` | Interno (ms06), sin token | **25-nov:** `{cashWithdrawable, liberaEn}`: lo que Alpaca deja retirar ya (retiene los depósitos ACH unos días, `hold_until`) y cuándo se libera la retención más próxima. `cashWithdrawable` null si el broker es el simulado; 503 si Alpaca no responde. |
| GET | `/interno/transferencias?movimiento_id=…` | Interno (ms06), sin token | **25-nov:** estado en el broker de los depósitos y retiros de ms06 (hasta 50 por consulta). Solo lectura. |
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

## S6-36 · Actualización de identificación

<!-- CU-34, RF-57. HU-08 CA3 en el backlog / HU-05 CA3 en la especificación.
     Un rechazo no confirma la edición local de ms01 como aplicada por el bróker. -->

Se consume `DatosIdentificacionActualizados` de ms01, sin modificar los flujos anteriores. Sobre plano v1:

```json
{
  "eventId": "5af188a7-33eb-4eae-9cd3-5a1dfbf1634b",
  "tipo": "DatosIdentificacionActualizados",
  "version": 1,
  "productor": "ms01",
  "ocurridoEn": "2026-11-20T20:00:00Z",
  "usuarioId": "427e3eb8-227b-4619-81c0-bdba3432189f",
  "versionDatos": 1,
  "origen": "EDICION_PERFIL",
  "campos": ["direccion.ciudad", "direccion.departamento", "nombre"]
}
```

`eventId` y `usuarioId` son UUID; `ocurridoEn` es UTC; `versionDatos` es entero positivo incremental por
usuario, independiente de `version` del contrato. `origen`: EDICION_PERFIL o CORRECCION_RECHAZO.
`campos` solo admite nombres conocidos, ordenados y sin repetidos. No admite valores personales adicionales.
Un contrato inválido va a DLQ; no se loguean cuerpos, valores ni motivos del bróker (RNF-10).

El consumidor guarda inbox y trabajo durable juntos; confirma RabbitMQ después del commit. La PK del inbox
deduplica `eventId`; una restricción única por usuario y versión evita repetir la operación aunque cambie
el UUID de entrega. El trabajador bloquea cuenta y trabajo para impedir envíos concurrentes de la misma
edición. Las versiones superadas por una posterior quedan OBSOLETA, sin PATCH ni respuesta obsoleta.
La tabla nueva solo conserva identificadores, versión, origen, nombres de campos, fechas, intentos y resultado.

### Valores y PATCH

El cliente existente de ms01 se amplía con
`GET /interno/usuarios/{usuarioId}/identificacion/versiones/{versionDatos}` (solo backend).
Respuesta: `{ usuarioId, versionDatos, campos: { "direccion.ciudad": "…", ... } }`.
Se comprueba que usuario, versión y conjunto de claves coincidan con el evento; esos valores no se persisten
en el trabajo ni en sus eventos. El endpoint anterior `/datos-broker` continúa sirviendo a la apertura;
no se usa como sustituto porque devuelve valores actuales sin instantánea de versión.

El puerto `BrokerEjecucion.actualizar_identificacion` delega en el adaptador real. Este consulta primero
`GET /v1/accounts/{id}` y después envía `PATCH /v1/accounts/{id}` solo con las claves solicitadas:

| Campo ms01 | Campo Alpaca |
|---|---|
| nombre / apellido | identity.given_name / family_name |
| identificacion.numeroDocumento / tipoDocumento | identity.tax_id / tax_id_type |
| identificacion.fechaNacimiento | identity.date_of_birth |
| identificacion.paisCiudadania / paisNacimiento / paisResidenciaFiscal | identity.country_of_citizenship / country_of_birth / country_of_tax_residence |
| direccion.linea / ciudad / departamento / codigoPostal / pais | contact.street_address / city / state / postal_code / country |

Se mantienen las normalizaciones de apertura (ASCII y departamento alfanumérico). `street_address` es una
lista. CC/CE/PASAPORTE se traduce a `NOT_SPECIFIED` como en apertura, no a un tipo fiscal inventado.
No se añaden datos de contacto, declaraciones, acuerdos o identidad que no estén en el evento.

La política por estado es configurable mediante `ALPACA_CAMPOS_IDENTIFICACION_POR_ESTADO` (JSON en entorno
o diccionario en Django). Sustituye la política candidata completa de
`infraestructura/identificacion_alpaca.py`: ACTIVE/APPROVED permiten solo dirección; SUBMITTED,
ACTION_REQUIRED, APPROVAL_PENDING y ACCOUNT_UPDATED permiten identificación y dirección. Un estado omitido
o una lista vacía rechaza la edición. Ejemplo para habilitar solo ciudad en ACTIVE:

```json
{"ACTIVE": ["direccion.ciudad"]}
```

**Pendiente de confirmar en sandbox:** estas listas son hipótesis configurables, no permisos garantizados.
Si cualquier campo está bloqueado, se rechaza la edición completa sin PATCH. La documentación oficial describe
el [PATCH de cuenta](https://docs.alpaca.markets/us/reference/patchaccount); no se considera que una respuesta
409 equivalga a éxito ni se aplica a este PATCH la recuperación de cuentas duplicadas del POST de apertura.

Si no hay `alpaca_account_id`, se reutiliza la preparación de `DatosBrokerActualizados`: cuenta PENDIENTE,
limpieza de datos de registro almacenados y nueva lectura de ms01 por el trabajador de apertura. El evento
de entrada queda reconocido y el trabajo marcado POR_APERTURA. No hay PATCH, tampoco después de que abra:
se confirma cuando el flujo existente registre la cuenta creada; si la apertura rechaza los datos, se
publica rechazo. Durante la espera no se confirma prematuramente a ms01.

### Resultados, reintentos y publicación

- Red/timeout, HTTP 429 o 5xx: espera exponencial persistida, con `BACKOFF_TOPE_SEGUNDOS`. Para Alpaca se
  respeta además `Retry-After`; no hay sleeps dentro del consumo o de la transacción del trabajo.
- Otros 4xx de ms01 o Alpaca, incluido 409, 401, 403, 404 y 422: rechazo controlado, sin reintentos.
  Este PATCH tampoco renueva token y repite automáticamente un 401. Los flujos anteriores sí conservan
  su comportamiento de autenticación/reintentos.
- No se propagan mensajes crudos de Alpaca al usuario: se usan motivos españoles breves, hasta 300 caracteres.
- En reintentos se consulta primero la cuenta. Si sus campos ya coinciden con la actualización normalizada,
  se confirma sin otro PATCH. El inbox elimina entregas duplicadas, pero un timeout después de que Alpaca
  aplicara un cambio no permite prometer una única petición HTTP si el GET no revela esos valores.

Nombres provisionales centralizados en `servicios/identificacion.py`:

| Evento | Datos adicionales al sobre v1 |
|---|---|
| CuentaBrokerActualizada | usuarioId (UUID), versionDatos (copiado del evento recibido) |
| ActualizacionBrokerRechazada | usuarioId, versionDatos, motivo (no vacío, máximo 300 caracteres) |

Ambos tienen `productor: ms05`, `version: 1`, un nuevo `eventId` UUID y `ocurridoEn` UTC. Resultado del trabajo
y fila de outbox se guardan en la misma transacción. El publicador existente usa routing key igual al tipo,
mensajes persistentes y publisher confirms; nunca se publica directamente desde el consumidor o adaptador.

### Infraestructura y migración pendientes

Vhost `/critico`, exchange topic durable `acciones.eventos`, entrada en `ms05.eventos` y respuestas en
`ms01.eventos`. Ambas colas y sus DLQ ya existen en inf05. En
`inf05-Ansible/roles/bases_datos/defaults/main.yml`:

- Agregar `DatosIdentificacionActualizados` y el binding anterior faltante `DatosBrokerActualizados`
  a `inf02_consumidores.critico.ms05`, conservando las cuatro entradas existentes.
- Agregar `CuentaBrokerActualizada` y `ActualizacionBrokerRechazada` a `inf02_consumidores.critico.ms01`,
  conservando sus cinco entradas existentes.

La plantilla `roles/bases_datos/templates/rabbitmq-definiciones.json.j2` ya genera cada binding desde
`acciones.eventos` a `msNN.eventos` con routing key literal. No se modifica ni se despliega infraestructura
en esta tarea. Aplicar `python manage.py migrate` para crear `actualizacion_identificacion` (0011) y reiniciar
consumidor/trabajador mediante el despliegue habitual. No hay dependencias nuevas ni pruebas añadidas/ejecutadas.

## Detalle: creación de cuentas en el broker (HU-08)

### Sobre de los eventos

Exchange `acciones.eventos` (tipo `topic`, durable) en el vhost `/critico`; la routing key es el `tipo`. Cola de ms05: `ms05.eventos`.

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

### `GET /interno/transferencias?movimiento_id=<uuid>&movimiento_id=<uuid>…`

ms06 lo consulta antes de aceptar un retiro: lo depositado que Alpaca aún no liquida no se puede retirar (Alpaca rechazaría la transferencia de salida). También lo usa para mostrar si un retiro ya llegó al banco. Va **sin `X-Internal-Token`**: es solo lectura y `/interno/*` solo existe en la red backend.

`200` (los movimientos que ms05 aún no registró no aparecen):

```json
{ "transferencias": [
  { "movimientoId": "uuid", "operacion": "DEPOSITO | RETIRO",
    "estado": "PENDIENTE | ENVIADA | COMPLETADA | RECHAZADA",
    "estadoBroker": "QUEUED | SENT_TO_CLEARING | COMPLETE | … | null",
    "monto": "100.00", "actualizadoEn": "2026-11-25T12:00:00+00:00" } ] }
```

`400` sin `movimiento_id`, con más de 50 o con uno que no sea UUID.

| Estado | Significado |
|---|---|
| `PENDIENTE` | Aún no se envía al broker (cuenta sin activar o falla temporal). |
| `ENVIADA` | Alpaca la aceptó; falta que se liquide. |
| `COMPLETADA` | Liquidada: en un depósito, el dinero ya se puede retirar; en un retiro, ya salió al banco. |
| `RECHAZADA` | Alpaca la rechazó o devolvió; ms06 la revirtió. |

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
