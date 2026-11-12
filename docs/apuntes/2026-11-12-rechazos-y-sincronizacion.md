# Rechazos de cuenta y sincronización de montos con Alpaca — 12 nov 2026

## Hallazgo (producción, 11–12 nov)

Revisión de `bd_ejecucion`, `bd_portafolio` y la Broker API:

| Problema | Usuarios | Efecto |
|---|---|---|
| Alpaca rechaza `invalid agreement: habeas_datos` | 2 registros del 11 y 12 nov | Desde que ms01 agregó el acuerdo `HABEAS_DATOS` (política de datos), **todo registro nuevo** quedaba sin cuenta. ms05 enviaba cualquier acuerdo desconocido en minúsculas. |
| `state must contain only alphanumeric and space ASCII characters` | 1 ("Bogotá D.C.") | `ascii_imprimible` quitaba la tilde, pero no los puntos. |
| Rechazos de transferencia del 8 y 9 nov sin compensar | 2 (USD 1.000.000 y USD 10.000) | Fueron anteriores al despliegue de la compensación; nadie corrió `compensar_transferencias --aplicar`. ms06 mostraba USD 1.010.000 que no existen en Alpaca y las órdenes salían con `insufficient buying power`. |
| Cuenta rechazada sin aviso | 3 | ms01 seguía mostrando el estado anterior; el usuario no sabía qué corregir. |

## Cambio

1. **Acuerdos:** solo se envían a Alpaca los que tienen equivalente (`CLIENTE_ALPACA` → `customer_agreement`). `HABEAS_DATOS` es un acuerdo con la plataforma.
2. **`state`:** `alfanumerico_ascii` deja letras, números y espacios (`Bogotá D.C.` → `Bogota D C`).
3. **Aviso del rechazo:** `CuentaBrokerCreada` (E15) con `estado: REJECTED`, `cuentaExternaId: null`, `motivo`, `campos` (campos del formulario de ms01 que nombra el mensaje de Alpaca) e `interno` (rechazo que corrige el equipo, no el usuario). También cuando la cuenta del broker ya pertenece a otro usuario (`campos: ["correo"]`).
4. **Corrección:** `DatosBrokerActualizados` (E34, de ms01) devuelve la cuenta RECHAZADA o PENDIENTE a PENDIENTE sin `datos_registro`; el trabajador pide a ms01 los datos nuevos y reintenta.
5. **Sincronización de montos sin intervención:**
   - `Transferencia.rechazo_publicado`: el trabajador publica en cada vuelta la compensación de todo rechazo que no la tenga (código `RECHAZO_PREVIO`). El comando `compensar_transferencias` sigue sirviendo para listar.
   - Las ENVIADA se consultan cada 60 s: `COMPLETE` → COMPLETADA; `RETURNED`, `REJECTED` o `CANCELED` → RECHAZADA y `TransferenciaRechazada` (código = estado de Alpaca). Antes una devolución posterior a la aceptación no se veía nunca.
6. **Migración 0006:** marca `rechazo_publicado` en los rechazos que ya tenían evento y reabre las cuentas rechazadas por los errores 1 y 2. Al desplegar: las 2 compensaciones viejas se publican solas y las 3 cuentas se reintentan.

## Verificación

`make calidad`: compileall, Ruff sin errores, Pylint 10/10, 96 pruebas (14 nuevas en `tests/test_rechazos_y_sincronizacion.py`), cobertura del 86 %.

## Efecto esperado al desplegar

- Laura (`9fdefe00`): ms06 revierte USD 1.000.000. Le queda una reserva de 40,80, así que el disponible pasa a -40,80 hasta que esa orden se rechace y libere la reserva; después queda en 0, igual que en Alpaca.
- Mateo Molina (`762be3e0`): ms06 revierte USD 10.000 y queda con 6.565,80, frente a 6.635,09 en Alpaca. La diferencia es la comisión interna.
- Las 3 cuentas rechazadas (`1910caab`, `cc912c36`, `a533ab6d`) se reintentan. Sus depósitos ya habían sido revertidos, así que tienen que depositar de nuevo.
