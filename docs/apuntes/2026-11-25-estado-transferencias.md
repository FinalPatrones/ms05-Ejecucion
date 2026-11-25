# 25-nov · Estado de las transferencias para ms06

Rama `feat/ms05/fondos/estado-transferencias`. Va con ms06 (`feat/ms06/fondos/retiros-por-transferencia`) y el frontend. Se despliega primero.

## Por qué

Un retiro hecho minutos después de un depósito fue rechazado por Alpaca: la transferencia de entrada aún no se liquidaba y Alpaca no deja sacar ese dinero. ms05 ya seguía cada transferencia hasta `COMPLETADA` (`seguir_transferencias`), pero nadie más lo sabía.

## Qué cambió

- `GET /interno/transferencias?movimiento_id=<uuid>&movimiento_id=<uuid>…` (hasta 50) devuelve, por cada movimiento de ms06 que ms05 tiene registrado, `operacion` (DEPOSITO/RETIRO), `estado` (PENDIENTE, ENVIADA, COMPLETADA, RECHAZADA), `estadoBroker`, `monto` y `actualizadoEn`. Los que no tiene no aparecen.
- **Sin `X-Internal-Token`**: es solo lectura, `/interno/*` solo existe en la red backend (inf01 no lo publica) y así no hace falta un secreto nuevo en ms06. Los endpoints que actúan (cancelar órdenes, cuentas) siguen con token.
- No cambia el modelo ni las migraciones.

## Verificación

En `python:3.13-slim`: Ruff sin avisos, Pylint 10/10, 143 pruebas (5 nuevas en `test_transferencias_interno.py`) y cobertura del 85 %.
