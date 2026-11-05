# 26-oct-2026 · Datos mínimos para crear la cuenta en Alpaca

Rama: `docs/ms05/cuentas/datos-minimos-alpaca` (desde `main`). S3-06 · HU-08 · RF-02 · CU-08.
Análisis completo y decisiones propuestas: `ProyectoFinal/docs/apuntes/2026-10-26-datos-minimos-registro-broker.md`.

## Hallazgo

`UsuarioRegistrado` trae `{ eventId, tipo, ocurridoEn, usuarioId, correo, nombre, apellido, telefono, roles }`. `POST /v1/accounts` de la Broker API pide mucho más:

- `contact`: dirección completa.
- `identity`: fecha de nacimiento, `tax_id` y `tax_id_type`, países de ciudadanía, nacimiento y residencia fiscal, y `funding_source`.
- `disclosures`: cuatro declaraciones sí/no.
- `agreements`: `customer_agreement`, con `signed_at` e `ip_address`.

Hoy ms01 no recoge esos datos, así que la creación de la cuenta fallaría siempre.

## Qué le toca a ms05 (si se aprueba la propuesta)

1. **Pedir los datos a ms01** con `GET /interno/usuarios/{id}/datos-broker` (red `backend`) al procesar cada cuenta PENDIENTE. **No** esperarlos dentro del evento: el evento se copia a `/soporte` y no debe llevar datos personales.
2. **Mapear** la respuesta de ms01 al cuerpo de Alpaca en el adaptador `AlpacaBrokerCuentas`. El resto del servicio no conoce los nombres de los campos de Alpaca (capa anticorrupción).
3. **No guardar en `bd_ejecucion`** el documento, la fecha de nacimiento ni la dirección. Solo el mapeo usuario ↔ cuenta, el estado y el motivo del rechazo.
4. **Rechazo (4xx):**
   - dejar la cuenta en RECHAZADA con los campos señalados por Alpaca (sin sus valores);
   - reabrir la creación al consumir `DatosIdentificacionActualizados` de ms01. Es un evento nuevo propuesto, con inbox por `event_id`.
5. **Logs:** nunca escribir el cuerpo de la petición a Alpaca ni el de su respuesta. Solo el estado HTTP, el `usuarioId` y los nombres de los campos rechazados.

## Para confirmar en el sandbox (primer paso de S3-06)

- [ ] Campos obligatorios y formatos vigentes de `POST /v1/accounts`: países alfa-3, valores de `funding_source` y `tax_id_type` para una cédula colombiana.
- [ ] Si el sandbox exige `documents` para no residentes en EE. UU.
- [ ] Estados por los que pasa la cuenta (SUBMITTED → APPROVED/ACTIVE) y si se aprueba sola en el sandbox.
- [ ] Probar solo con **datos ficticios**.

## Nota del repositorio

Es el primer contacto con este repositorio según `repositorios/CLAUDE.md` §9: en esta rama se crean `docs/apuntes/`, `docs/backlog.md` y la entrada `docs/pr/` del `.gitignore`. Faltan los dos linters (Ruff y Pylint), el `Makefile` y `calidad.yml`, que quedan en el backlog para la rama de S3-06.
