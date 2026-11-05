# 2026-11-05 · Órdenes en Alpaca, ejecución parcial y fondeo (S4-07)

## Qué se hizo

- **Sobre plano.** `mensajeria/sobre.py` publica el sobre plano del contrato común
  (`docs/arquitectura/contratos-eventos.md` §1.2), igual que ms01, ms04 y ms06. Al leer acepta
  también el formato anterior con `datos`. Antes ms05 exigía `datos` y descartaba a la DLQ los
  `UsuarioRegistrado` reales de ms01.
- **`CuentaBrokerCreada`** ahora lleva `cuentaExternaId` y `estado` (E15), que es lo que lee ms01.
- **`OrdenLista` → Alpaca.** El consumidor anota la orden (`orden_externa`, POR_ENVIAR) con inbox.
  El trabajador la envía a `POST /v1/trading/accounts/{id}/orders` con `client_order_id` = ID de
  ms04 (un reintento adopta la orden existente). Rechazo del broker (403/422, p. ej.
  *insufficient buying power*) → `OrdenRechazada` origen BROKER. Falla temporal → reintentos con
  espera; al agotarlos o sin cuenta en el broker → `OrdenRechazada` origen ENVIO.
- **Seguimiento por consulta** cada segundo de las órdenes abiertas. Cada aumento de `filled_qty`
  es una ejecución: `OrdenEjecucionParcial` u `OrdenEjecutada` con la porción y su precio
  (calculado desde el acumulado: `(qty·avg − valor anterior) / Δqty`). `ejecucionId` =
  `<orden Alpaca>:<cantidad acumulada>` (determinístico, idempotente). Cancelada, vencida o
  rechazada en el broker → `OrdenRechazada` con `codigo` = estado de Alpaca.
- **Fondeo.** `FondosDepositados`/`FondosRetirados` (ms06) → transferencia ACH en la Broker API.
  Si la cuenta no tiene relación ACH se crea con un banco ficticio del sandbox.
- **Comando `trabajador`**: cuentas, envíos, seguimiento, transferencias y publicación del outbox
  en un solo proceso (la VPS tiene poca memoria). En `main` no corrían ni `trabajador_cuentas` ni
  `publicar_outbox`: por eso el sandbox no tenía ninguna cuenta. inf04 lo agrega como
  `ms05-trabajador`.
- `ALPACA_TOKEN_URL` toma por defecto el del sandbox (en Infisical `/ms05` no existe).
- Calidad: `Makefile`, `pyproject.toml` (Ruff, Pylint, cobertura ≥ 80 %) y `calidad.yml`.

## Verificado en el sandbox (4-nov, script aparte)

- Cuenta nueva: SUBMITTED → ACTIVE en ~2 min. Relación ACH y transferencia INCOMING aceptadas
  (QUEUED); el saldo no se acredita al instante.
- Orden sin poder de compra: `403 {"message":"insufficient buying power"}` → se trata como rechazo.

## Pendiente

- Flujo `trade_updates` (SSE) en vez de consulta periódica; conciliación (`/admin/conciliacion`).
- `POST /interno/ordenes/{id}/cancelar` y `estado-externo` para la cancelación desde ms04 (S5).
- Avisar a ms06 si una transferencia queda rechazada en el broker (hoy solo se registra).
