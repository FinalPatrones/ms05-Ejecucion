# Backlog — ms05 Ejecución

Tareas propias de este repositorio. Las globales y de interoperabilidad están en `ProyectoFinal/backlog.md`.

Estados: `[ ]` pendiente · `[~]` en curso · `[x]` hecho (con fecha).

## Hecho

- [x] 25-nov · `GET /interno/cuentas/{id}/retirable` (`cash_withdrawable` de Alpaca y fin de la retención de los depósitos) y `GET /interno/transferencias?movimiento_id=…` (solo lectura, sin token): estado en Alpaca de los depósitos y retiros de ms06, para que no acepte retiros de dinero aún no liquidado y muestre si un retiro ya salió al banco. Rama `feat/ms05/fondos/estado-transferencias`. Apunte `2026-11-25-estado-transferencias.md`.
- [x] 15-nov · `comisionistaId` de `OrdenLista` se guarda en la orden (migración 0010) y viaja en `OrdenEjecutada`/`OrdenEjecucionParcial`, para que ms06 divida la comisión de las órdenes firmadas por un comisionista. Rama `feat/ms05/ejecucion/comisionista-en-ejecucion`.
- [x] 12-nov · Rechazos de cuenta con aviso y corrección: `CuentaBrokerCreada` con `estado: REJECTED`, `motivo`, `campos` e `interno`; `DatosBrokerActualizados` (E34) reabre la cuenta. No se envía `HABEAS_DATOS` a Alpaca y `state` queda sin puntuación. La migración 0006 reabre las 3 cuentas rechazadas por esos errores. Rama `fix/ms05/cuentas/rechazos-y-sincronizacion-de-fondos`. Apunte `2026-11-12-rechazos-y-sincronizacion.md`.
- [x] 12-nov · Sincronización automática de montos: el trabajador sigue las transferencias ENVIADA hasta COMPLETE (COMPLETADA) o las compensa si Alpaca las devuelve, rechaza o cancela, y publica solo la compensación de todo rechazo sin `TransferenciaRechazada` (sin correr `compensar_transferencias`).
- [x] 09-nov · Compensación de fondos: un rechazo de Alpaca (o la cuenta RECHAZADA) deja la transferencia RECHAZADA y publica `TransferenciaRechazada` (E33); sin reintentos infinitos. Comando `compensar_transferencias` para los rechazos anteriores. Rama `fix/ms05/fondos/rechazo-de-transferencias`. Apunte `2026-11-09-compensacion-de-fondos.md`.
- [x] 16-oct · Esqueleto de Django 6.1.2, README, contratos iniciales, Dockerfile, salud y despliegue automático en la VPS.
- [x] 26-oct · Apunte de datos mínimos para la cuenta en Alpaca (`docs/apuntes/2026-10-26-datos-minimos-alpaca.md`).

## Pendiente

- [ ] Ruff + Pylint, `Makefile` (`make calidad`, `make integracion`) y `.github/workflows/calidad.yml` (primer contacto, §9 de las reglas).
- [ ] Confirmar en el sandbox los campos y formatos de `POST /v1/accounts` (países alfa-3, `funding_source`, `tax_id_type` de una cédula colombiana, `documents`).
- [ ] Credenciales de la Broker API (OAuth2 *client credentials*) desde Infisical `/ms05` — depende de S2-15.
- [ ] Creación de la cuenta al consumir `UsuarioRegistrado` (inbox), con datos de `GET /interno/usuarios/{id}/datos-broker` de ms01, reintentos con backoff y `CuentaBrokerCreada` por outbox — S3-06.
- [x] 12-nov · Reabrir las cuentas RECHAZADAS al consumir `DatosBrokerActualizados` (E34).
- [ ] Corrección de datos de una cuenta ya ACTIVA (`PATCH /v1/accounts/{id}` en Alpaca).
- [ ] Seguir el estado de la cuenta después de `SUBMITTED` (`ACTION_REQUIRED`, `REJECTED` tardío) y avisarlo con E15.
- [ ] `GET /interno/cuentas/{usuarioId}` con el estado y los campos rechazados.

## 2026-11-05 · S4-07 (rama `feat/ms05/ejecucion/ordenes-alpaca-fondeo`)

- [x] Sobre plano del contrato común (lee también el anidado).
- [x] `OrdenLista` → orden MARKET/LIMIT en Alpaca, seguimiento con ejecución parcial y `OrdenRechazada`.
- [x] `FondosDepositados`/`FondosRetirados` → transferencia ACH en el sandbox.
- [x] Comando `trabajador` (cuentas, órdenes, transferencias y outbox).
- [x] `make calidad`: compileall, Ruff, Pylint, 62 pruebas, cobertura 83 %.
- [ ] Flujo SSE `trade_updates`, conciliación y cancelación en el broker (S5).

## S5

- [x] S5-05 · Órdenes Stop Loss y Take Profit como órdenes nativas implementadas y probadas con pruebas unitarias.
- [ ] S5-05 · Prueba en el sandbox de Alpaca: confirmar que acepta órdenes de venta stop y limit con `time_in_force=gtc`, que el estado `stopped` no libera la reserva antes de tiempo y que la ejecución actualiza la orden. ms04 y ms05 deben desplegarse juntos.