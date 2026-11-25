# 25-nov · Estado de las transferencias para ms06

Rama `feat/ms05/fondos/estado-transferencias`. Va con ms06 (`feat/ms06/fondos/retiros-por-transferencia`) y el frontend. Se despliega primero.

## Por qué

Un retiro hecho minutos después de un depósito fue rechazado por Alpaca: la transferencia de entrada aún no se liquidaba y Alpaca no deja sacar ese dinero. ms05 ya seguía cada transferencia hasta `COMPLETADA` (`seguir_transferencias`), pero nadie más lo sabía.

## Qué cambió

- `GET /interno/transferencias?movimiento_id=<uuid>&movimiento_id=<uuid>…` (hasta 50) devuelve, por cada movimiento de ms06 que ms05 tiene registrado, `operacion` (DEPOSITO/RETIRO), `estado` (PENDIENTE, ENVIADA, COMPLETADA, RECHAZADA), `estadoBroker`, `monto` y `actualizadoEn`. Los que no tiene no aparecen.
- **Sin `X-Internal-Token`**: es solo lectura, `/interno/*` solo existe en la red backend (inf01 no lo publica) y así no hace falta un secreto nuevo en ms06. Los endpoints que actúan (cancelar órdenes, cuentas) siguen con token.
- `GET /interno/cuentas/{usuarioId}/retirable` → `{cashWithdrawable, liberaEn}`: el `cash_withdrawable` real de la cuenta en Alpaca y el `hold_until` más próximo de sus depósitos. En la VPS se vio que Alpaca retiene los depósitos ACH unos días aunque estén `COMPLETE` y rechaza con 403 `forbidden` las salidas antes de liberarlos. `cashWithdrawable` es null con el broker simulado; 503 si Alpaca no responde.
- No cambia el modelo ni las migraciones.

## Verificación

En `python:3.13-slim`: Ruff sin avisos, Pylint 10/10, 150 pruebas (12 nuevas en `test_transferencias_interno.py` y `test_alpaca_ordenes.py`) y cobertura del 85 %.
