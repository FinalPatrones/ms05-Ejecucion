# 2026-11-05 · Las cuentas de Alpaca nunca se creaban: datos desde ms01

## Hallazgo
`UsuarioRegistrado` de ms01 solo trae `usuarioId`, `correo`, `nombre`, `apellido`, `telefono` y
`roles`. La identidad, la dirección, las declaraciones y los acuerdos (datos sensibles) no viajan
por el bus: ms01 los expone en `GET /interno/usuarios/{id}/datos-broker` (acordado el 27-oct).
ms05 los esperaba dentro del evento, así que **toda cuenta quedaba RECHAZADA** con "falta el dato
obligatorio" y ninguna orden podía enviarse (el sandbox tenía 0 cuentas). Además, los
`UsuarioRegistrado` de antes del sobre plano se fueron a la DLQ y esos usuarios ni siquiera
tienen fila en `cuenta_broker`.

## Corrección
- `identidad/ms01.py`: pide los datos a ms01 y los traduce al formato interno (origen de fondos →
  `funding_source`, `CLIENTE_ALPACA` → `customer_agreement`, documento con `NOT_SPECIFIED`).
- La creación de la cuenta los pide cuando faltan; si ms01 no responde o no los tiene, reintenta
  con espera.
- Un usuario sin fila en `cuenta_broker` que envía una orden o deposita queda con su cuenta
  PENDIENTE (se crea con los datos de ms01).
- La orden espera (hasta `ORDENES_ESPERA_CUENTA_SEGUNDOS`, 15 min) a que la cuenta exista y
  Alpaca la pase a ACTIVE (`GET /v1/accounts/{id}`), sin gastar intentos de envío.
- Migración 0004: vuelve a PENDIENTE las cuentas rechazadas por falta de datos.

## Verificación
`make calidad`: 69 pruebas, cobertura 84 %, Ruff y Pylint 10/10.

## Estado de la integración (UI-ADM-08 · AUD-225 "API keys")
`GET /admin/broker/estado` (por inf01: `/api/admin/broker/estado`, solo ADMINISTRADOR): si las
credenciales OAuth2 están configuradas (sin mostrarlas), si se obtiene el token y responde la
Broker API (latencia), cuentas por estado, órdenes por estado y transferencias pendientes.

## Integración (AUD-219)
- Bróker simulado: `BROKER_CUENTAS_BACKEND=falso` (`broker/falso.py`) cubre cuentas, órdenes
  (con ejecución parcial), estado de la cuenta y transferencias.
- Postman (`make integracion`, `postman/`): salud, cuenta inexistente (404) y estado del broker
  (403 sin rol, 200 como administrador sin exponer credenciales). Contra un ms05 local con el
  bróker simulado: 4 peticiones, 5 aserciones, 0 fallas. El `Makefile` traía `MS02_URL` de la
  plantilla de ms02; ahora es `MS05_URL`.
- La saga completa con RabbitMQ (OrdenLista → orden → OrdenEjecutada) se prueba en inf04 con
  `make saga` (PR inf04 #9): `SAGA OK`.

## Alpaca rechaza tildes (6-nov)
En producción la primera cuenta creada con los datos de ms01 quedó RECHAZADA:
`city must contain only printable/visible/non-control ASCII characters` (la ciudad tenía tilde).
`broker/alpaca.py` pasa nombres y dirección a ASCII imprimible antes de enviarlos
(`Bogotá` → `Bogota`, `Ñuñoa` → `Nunoa`, `Straße` → `Strasse`; los espacios de control se vuelven
espacio y lo que no tiene equivalente se descarta). La migración 0005 reencola las cuentas
rechazadas por ese motivo; la transferencia pendiente del usuario sigue sola cuando la cuenta
queda activa. `make calidad`: 77 pruebas.
