# ms05 — Ejecución

Microservicio de **Acciones UD**, plataforma web de day trading del proyecto final de *Diseño Arquitectural de Software y Patrones* (Universidad Distrital).

| Campo | Valor |
|---|---|
| ID | ms05 |
| Dominio | Trading |
| Lenguaje / framework | Python · Django |
| Almacenamiento | db01 PostgreSQL (`bd_ejecucion`) |
| Externos | ext01 Alpaca Broker API (sandbox) |
| Contratos | [contratos.md](contratos.md) (borrador) |
| Estado | Esqueleto del framework inicializado; sin lógica de negocio |

## Qué hace

Es la **única pieza del sistema que se comunica con el broker**. Crea las cuentas de los usuarios en Alpaca, envía las órdenes, recibe sus ejecuciones y traduce todo al modelo interno.

- Creación de la cuenta del usuario en Alpaca al recibir `UsuarioRegistrado` y almacenamiento del mapeo usuario–cuenta.
- Envío de órdenes con un identificador de cliente igual al identificador interno (idempotencia ante reintentos).
- Uso de los tipos de orden **nativos** del broker cuando están soportados (limit, stop), en lugar de dispararlos internamente.
- Consumo del flujo de eventos del broker: ejecución parcial, total, rechazo y cancelación.
- Traducción de los estados del broker a los estados internos.
- Cancelación en el broker y consulta de estado para validar cancelaciones.
- Reintentos con espera exponencial respetando el límite de peticiones del broker.
- Conciliación periódica entre las órdenes abiertas internas y las del broker.

## Para qué lo hace

El enunciado pide que los usuarios operen a través de un broker externo. Si varios servicios hablaran con Alpaca, cualquier cambio en su API o en sus estados se propagaría por todo el sistema, y un reintento mal manejado podría duplicar una orden real. ms05 **aísla al broker** detrás de una capa anticorrupción, garantiza que cada orden se envíe una sola vez y mantiene el estado interno alineado con el del broker.

## Cómo lo hace

**Stack previsto**

- Django (modelos, migraciones y admin para el mapeo de cuentas y órdenes).
- **`alpaca-py`**, SDK oficial que incluye Broker API, Trading y streaming de eventos.
- Un proceso trabajador (management command o Celery) que consume `OrdenLista` de RabbitMQ y otro que escucha el flujo de eventos del broker.
- Cliente de RabbitMQ para inf02, vhost `/critico`.

**Puerto `BrokerEjecucion`:** el dominio depende de una interfaz, no de Alpaca. El adaptador real usa `alpaca-py`; en pruebas se usa un broker simulado.

**Idempotencia:** el `client_order_id` enviado a Alpaca es el ID interno de la orden; si se reintenta, Alpaca rechaza el duplicado. Además, un **inbox** por `event_id` evita procesar dos veces el mismo `OrdenLista`.

**Aislamiento de fallos (bulkhead):** si el broker no responde, las órdenes esperan en su cola sin afectar al resto del sistema.

**Publicación de eventos:** outbox transaccional en `bd_ejecucion`.

**Datos**

| Almacén | Contenido |
|---|---|
| db01 · `bd_ejecucion` | mapeo de cuentas, mapeo de órdenes (ID interno ↔ ID externo), registro de llamadas, inbox, outbox |

**Eventos**

- Publica: `OrdenEjecutada`, `OrdenEjecucionParcial`, `OrdenRechazada`, `CuentaBrokerCreada`.
- Consume: `OrdenLista` (ms04), `UsuarioRegistrado` (ms01).

**Principios de diseño**

| Principio | Qué facilita |
|---|---|
| Capa anticorrupción | Ningún otro servicio conoce el modelo ni los estados del broker. |
| Puerto/adaptador | Cambiar de broker o usar uno simulado en pruebas. |
| Idempotencia | Los reintentos no duplican órdenes. |
| Aislamiento de fallos | Una caída del broker no tumba el sistema. |
| Conciliación | Detecta y corrige diferencias entre el sistema y el broker. |

## Pendientes

- Crear cuentas por usuario requiere la **Broker API** (sandbox), no la Trading API, que opera una sola cuenta propia.
- **PV-03:** confirmar qué tipos de orden se envían como nativos.

## Ejecución local

Esqueleto generado con `django-admin startproject config .` (Django 6.1.2) y la app `ejecucion`.

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python manage.py test        # pruebas
python manage.py runserver   # levanta el servicio en http://localhost:8000
```

Requiere Python 3.12 o superior. Por ahora usa SQLite; la conexión a db01 (PostgreSQL) se configura al implementar.

## Referencias

- Catálogo de arquitectura, sección 4.2 y sección 8 (ext01).
- [contratos.md](contratos.md)
