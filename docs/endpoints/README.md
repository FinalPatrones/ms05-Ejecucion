# ms05 — Ejecución (Bróker API)

Este microservicio es la única pasarela del sistema encargada de comunicarse con el bróker externo (**Alpaca Broker API**, `ext01`)[cite: 25, 26, 43]. Gestiona el ciclo de vida operativo de las cuentas de usuario, el envío y la cancelación de órdenes, y traduce los eventos del bróker al modelo interno[cite: 25].

---

##  Archivos de la Documentación
* **`ms05-ejecucion.yaml`**: Especificación OpenAPI 3.0.3 con los contratos de integración interna y administración.

---

##  Resumen de Endpoints

| Método y Ruta | Rol / Seguridad | Propósito |
| :--- | :--- | :--- |
| `GET /interno/ordenes/{id}/estado-externo` | Red Interna (`backend`) | Consulta el estado actual de una orden directamente en el bróker (usado por `ms04` antes de cancelar)[cite: 25]. |
| `POST /interno/ordenes/{id}/cancelar` | Red Interna (`backend`) | Envía la solicitud formal de cancelación de una orden al bróker[cite: 25]. |
| `GET /interno/cuentas/{usuarioId}` | Red Interna (`backend`) | Devuelve el mapeo y estado de la cuenta asociada al usuario en el bróker[cite: 25, 26]. |
| `POST /admin/conciliacion` | JWT (Administrador) | Dispara manualmente la sincronización entre las órdenes abiertas internas y el bróker[cite: 25]. |
| `GET /admin/broker/estado` | JWT (Administrador) | Evalúa la salud de la conectividad y latencia con el bróker externo[cite: 25, 26]. |
| `GET /salud` | Público (Sin JWT) | *Health check* operativo del microservicio. |

---

##  Consideraciones Técnicas
* **Idempotencia:** Las peticiones hacia el bróker utilizan identificadores únicos mapeados desde el núcleo de órdenes para prevenir duplicidades ante reintentos de red[cite: 25, 26].
* **Aislamiento:** Al operar en la red interna del `backend`, las rutas `/interno/*` no se exponen al Gateway público (`inf01`)[cite: 10].