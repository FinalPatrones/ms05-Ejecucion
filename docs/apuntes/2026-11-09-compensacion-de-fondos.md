# Compensación de la saga de fondos — 9 nov 2026

## Hallazgo

Se validó en producción con `ProyectoFinal/docs/despliegue/validar-fondos-alpaca.sh`. De 5 depósitos, solo 2 llegaron a Alpaca. ms06 había acreditado los 5, así que USD 1.020.000 de saldo interno no existían en el broker:

| Depósito | Qué pasó |
|---|---|
| USD 1.000.000 | Alpaca: `maximum total daily transfer allowed is $50000`. |
| USD 10.000 | Alpaca: `maximum number of ACH transfers allowed is 1 per trading day in each direction`. |
| USD 10.000 | La cuenta del usuario en Alpaca estaba RECHAZADA; ms05 llevaba 567 reintentos. |

Las transferencias RECHAZADA no avisaban a nadie y la cuenta rechazada se reintentaba sin fin.

## Cambio

- **Rechazo del broker:** ms05 deja la transferencia RECHAZADA y publica `TransferenciaRechazada` (E33) en la misma transacción. ms06 la revierte y ms08 avisa al usuario.
- **Cuenta RECHAZADA:** se rechaza de una vez, con código `CUENTA_RECHAZADA` y sin llamar al broker.
- **Fallas temporales** (red, 429, 5xx): se siguen reintentando, sin compensar.
- **Rechazos anteriores al cambio:** `python manage.py compensar_transferencias` los lista, y con `--aplicar` publica su evento (código `RECHAZO_PREVIO`). Es idempotente: no publica dos veces el mismo movimiento.

## Verificación

`make calidad`: Ruff y Pylint 10/10; 82 pruebas, 5 nuevas en `tests/test_fondos.py`; cobertura del 86 %.
