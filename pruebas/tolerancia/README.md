# AUD-186 — entorno Docker de integración local

Exclusivo de QA, con datos y credenciales ficticios. Esta fase prepara el entorno;
no corrige D-01/D-02/D-03 ni certifica todavía aislamiento o consistencia financiera.

## Componentes y aislamiento

- PostgreSQL 17: base `ejecucion_qa`, volumen propio.
- RabbitMQ 4: vhost `/qa`, usuario ficticio `qa` / `qa-local`, volumen propio y topología mínima.
- `ms05-web`, `ms05-consumidor` y `ms05-trabajador`: procesos/contenedores independientes,
  con la misma imagen construida desde el [Dockerfile existente](../../Dockerfile).
- `alpaca-mock`: servidor HTTP existente, con evidencia JSONL en un volumen propio.
- `migrar`: tarea de una sola ejecución; los procesos de ms05 esperan su salida correcta.
- `acceso-local`: pequeño reenvío HTTP con biblioteca estándar para los dos puertos locales.

Los servicios de ms05, PostgreSQL, RabbitMQ y mock pertenecen al proyecto Compose
`ms05-tolerancia-qa` y solo a su red `qa` con `internal: true`. No se conectan a redes
externas ni a otros proyectos. Solo `acceso-local` tiene además la red puente `acceso`;
publica
`127.0.0.1:59115` (web) y `127.0.0.1:59775` (mock). PostgreSQL, AMQP y la consola de
RabbitMQ no tienen puertos publicados. No hay `container_name` ni volúmenes externos.

En este motor Docker los bindings de contenedores en red interna no se activaron.
Por eso el [acceso local](./acceso_local.py) reenvía exclusivamente a `ms05-web:8000`
y `alpaca-mock:8765`: no acepta destinos desde URL, Host o variables, ni sigue redirecciones.
No es una salida genérica para los demás contenedores ni cambia sus redes. No usa
dependencias nuevas y el archivo se monta solo de lectura en ese contenedor de QA.

Los [ajustes Docker](../../config/settings_qa_docker.py) fijan PostgreSQL, RabbitMQ,
Alpaca y OAuth2 a estos servicios; no aceptan URLs de producción por variables heredadas.
La barrera de salida de los procesos probados es la red interna, no las credenciales.
La entrada local usa los destinos fijos descritos. No se cargan archivos
de entorno productivos. No agregue redes externas ni use `network_mode: host`.
Los ajustes SQLite y guardias de conexión de [las pruebas unitarias](../../config/settings_qa.py)
permanecen intactos. La imagen instala únicamente los requisitos existentes de ms05;
no incluye pytest ni nuevas dependencias. La descarga inicial de imágenes/paquetes
ocurre durante la construcción, antes de la ejecución aislada.

## Inicio desde Ubuntu/WSL

Requiere Docker Engine accesible y el plugin Docker Compose v2, con soporte de
`service_completed_successfully`. Desde la raíz de `ms05-Ejecucion`, en una misma terminal:

```bash
dc() { docker compose -p ms05-tolerancia-qa -f pruebas/tolerancia/docker-compose.yml "$@"; }
dc config --quiet
dc up -d --build
dc ps -a
dc logs --tail=100 migrar
```

`migrar` debe aparecer como `Exited (0)`. PostgreSQL, RabbitMQ y mock deben estar healthy;
web debe llegar a healthy, y consumidor/trabajador permanecer en ejecución. Los servicios
no se reinician indefinidamente ante errores: revise los logs si alguno termina.
Un estado healthy de RabbitMQ comprueba su puerto AMQP; la publicación con confirmación
y el consumo posterior comprueban la topología real.
El `-p` explícito evita heredar otro nombre de proyecto desde `COMPOSE_PROJECT_NAME`.

```bash
curl --fail http://127.0.0.1:59115/salud
curl --fail http://127.0.0.1:59775/__control/configuracion
dc exec rabbit rabbitmqctl list_queues -p /qa name messages_ready messages_unacknowledged consumers
```

`/salud` es el endpoint existente y solo prueba respuesta web; no certifica por sí mismo
acceso a BD ni estado del trabajador.

## Orden sintética por RabbitMQ

La [utilidad de escenario](./escenario.py) solo funciona con
`DJANGO_SETTINGS_MODULE=config.settings_qa_docker`, ya fijado por Compose.
No añade endpoints de negocio. El usuario sintético predeterminado es
`11111111-1111-4111-8111-111111111111`.

```bash
dc exec ms05-web python -m pruebas.tolerancia.escenario preparar
dc exec ms05-web python -m pruebas.tolerancia.escenario publicar
dc exec ms05-web python -m pruebas.tolerancia.escenario estado
curl --fail http://127.0.0.1:59775/__control/ordenes
```

`preparar` crea la cuenta ACTIVE ficticia en el mock y su asociación local, sin ms01.
Repetirlo reutiliza la cuenta. `publicar` genera IDs nuevos y el sobre plano v1 mediante
el serializador real; representa al productor ausente ms04 y publica `OrdenLista`
con persistencia, `mandatory` y publisher confirms. Imprime `event_id` y `orden_id`.
**No inserta órdenes ni filas de Inbox directamente:** debe hacerlo el consumidor real.
La reserva del evento es únicamente un UUID sintético: no existe una reserva en ms06.

`estado` muestra cuentas del usuario, hasta 50 órdenes, y los últimos registros de Inbox
y Outbox de este entorno. La creación de la cuenta local es la única preparación por ORM.
La aceptación normal debe llegar a `ENVIADA`, con `alpaca_order_id` y una sola orden externa
con `client_order_id` igual al `orden_id`; inicialmente la cantidad ejecutada es cero.
Espere una vuelta del trabajador y repita `estado` si aún figura `POR_ENVIAR`.

Opciones:

```bash
dc exec ms05-web python -m pruebas.tolerancia.escenario publicar --numero 3
# Sustituir el UUID por uno obtenido de publicar:
dc exec ms05-web python -m pruebas.tolerancia.escenario estado --orden UUID_DE_LA_ORDEN
```

## Procedimiento preparado para Bulkhead

1. Arranque el entorno y publique la orden normal anterior.
2. Configure solo el envío de órdenes, manteniendo accesibles los controles:

```bash
curl --fail -X POST http://127.0.0.1:59775/__control/configuracion \
  -H 'Content-Type: application/json' \
  -d '{"operacion":"crear_orden","modo":"caido_503","veces":null}'
# Alternativa: demora 5 s frente al timeout de ms05 de 1 s.
curl --fail -X POST http://127.0.0.1:59775/__control/configuracion \
  -H 'Content-Type: application/json' \
  -d '{"operacion":"crear_orden","modo":"timeout","timeout":5,"veces":null}'
```

3. Publique y consulte mientras el trabajador está ocupado:

```bash
dc exec ms05-web python -m pruebas.tolerancia.escenario publicar --numero 3
dc exec ms05-web python -m pruebas.tolerancia.escenario estado
curl --fail http://127.0.0.1:59115/salud
curl --fail -H 'X-Internal-Token: qa-interno-ficticio' \
  http://127.0.0.1:59115/interno/cuentas/11111111-1111-4111-8111-111111111111
dc logs --tail=100 ms05-consumidor ms05-trabajador
```

Compruebe que los `event_id` publicados aparecen en Inbox y sus `orden_id` en la BD,
aunque Alpaca falle. La consulta interna de cuenta añade una lectura real de PostgreSQL
a la comprobación web. Las consultas anteriores son observación, no medición exhaustiva
de latencia o disponibilidad.

4. Recupere el mock sin reiniciar ms05:

```bash
curl --fail -X POST http://127.0.0.1:59775/__control/configuracion \
  -H 'Content-Type: application/json' \
  -d '{"operacion":"crear_orden","modo":"ok","veces":null}'
dc exec ms05-web python -m pruebas.tolerancia.escenario estado
curl --fail http://127.0.0.1:59775/__control/ordenes
```

Las órdenes POR_ENVIAR esperan su `proximo_intento_en`. Con 503 rápidos pueden agotarse
los cinco intentos tras unos 30 s más el trabajo de los lotes: recupere antes si desea
observar recuperación temprana. Una FALLIDA no se reactiva automáticamente (TF-07).
Una petición timeout ya iniciada conserva su modo hasta terminar; cambiarlo afecta
las solicitudes siguientes. No confunda accepted/ENVIADA con filled/EJECUTADA.

5. Compruebe persistencia reiniciando únicamente el trabajador:

```bash
dc exec ms05-web python -m pruebas.tolerancia.escenario estado
dc restart ms05-trabajador
dc exec ms05-web python -m pruebas.tolerancia.escenario estado
dc ps -a
```

Compare los mismos IDs, Inbox y Outbox antes/después; PostgreSQL y RabbitMQ no se reinician.
Para observar una orden pendiente durante ese reinicio, mantenga el modo timeout y
recupérelo después. Esta fase no automatiza todavía las aserciones de Bulkhead.

## Evidencia, logs y parada

```bash
curl --fail http://127.0.0.1:59775/__control/llamadas
dc exec alpaca-mock cat /tmp/evidencias/llamadas.jsonl
dc logs --tail=150 ms05-web ms05-consumidor ms05-trabajador alpaca-mock
# Seguimiento continuo; Ctrl+C solo termina la visualización:
dc logs -f ms05-consumidor ms05-trabajador
# Detener conservando contenedores y volúmenes:
dc stop
# Retirar únicamente los contenedores y la red del proyecto, conservando volúmenes:
dc down
```

La cola `qa.evidencias` retiene los eventos de resultado para que el publicador de Outbox
tenga destinos válidos aun sin ms04/ms06. Consultar `publicado_en` e inspeccionar esa cola
no demuestra liquidación financiera. No hay consumidores de esa cola en esta fase.
No se emplean comandos globales de limpieza ni `down -v`.

## Persistencia y limitaciones

- PostgreSQL, RabbitMQ y JSONL tienen volúmenes con prefijo del proyecto QA. Reiniciar
  únicamente ms05 conserva también las órdenes en memoria del mock, que sigue vivo.
- El mock **no persiste sus cuentas/órdenes en memoria**: reiniciarlo o recrearlo las pierde.
  El JSONL conservado no restaura estado. Tras `down`/`up` pueden quedar órdenes de PostgreSQL
  que apunten a IDs externos perdidos; no interprete eso como un defecto nuevo de ms05.
  La utilidad rechaza reasociar una cuenta diferente si ya hay órdenes del usuario.
  Para un escenario nuevo use otro UUID en todos los comandos, por ejemplo:

```bash
dc exec ms05-web python -m pruebas.tolerancia.escenario \
  --usuario 22222222-2222-4222-8222-222222222222 preparar
dc exec ms05-web python -m pruebas.tolerancia.escenario \
  --usuario 22222222-2222-4222-8222-222222222222 publicar
```

- `/tmp` del mock usa un volumen que hereda los permisos de la imagen; su proceso sigue
  siendo el usuario no privilegiado app. Los JSONL son solo datos sintéticos.
- Los healthchecks del mock también quedan en su historial/JSONL. Para medir intentos
  filtre por la ruta de órdenes y `client_order_id`.
- No hay respaldo de broker, conciliación financiera, prueba global de carga ni ms01/ms04/ms06.
- Los defectos conocidos de [la fase 3](../../docs/pruebas/AUD-186.md) permanecen intactos.
- La ejecución dentro de la red interna no necesita Internet; construir la imagen y
  descargar las imágenes base sí requiere que estén disponibles localmente o acceso al registro.

## Validación realizada el 25 de noviembre de 2026

- `docker compose config --quiet`: correcto.
- Construcción con el Dockerfile existente: correcta, sin cambiar requisitos.
- PostgreSQL, RabbitMQ, mock y web: healthy; migración: salida 0.
- Consumidor y trabajador: procesos independientes en ejecución, confirmados por sus logs.
- Creación de cuenta ficticia y asociación en PostgreSQL: correcta.
- Publicación confirmada de `OrdenLista` por RabbitMQ: correcta.
- Inbox: una fila con event ID `e5163cf0-4c00-4ef0-ade3-c21d29cce872`.
- Orden interna `89e1e364-12c3-4823-83a8-802e3ae7f6fe`: ENVIADA, cero intentos fallidos,
  cantidad ejecutada cero. ID externo `8ab5067f-6c95-4475-aa97-ff0d9b174d87`.
- Mock: una orden accepted, `client_order_id` igual al ID interno y `filled_qty: "0"`.
- Outbox vacío: esperado porque no se simuló ninguna ejecución ni rechazo.
- Respuesta web desde WSL por `127.0.0.1:59115/salud`: HTTP correcto.
- Consulta de órdenes del mock desde WSL por `127.0.0.1:59775`: correcta.
- Ruff sin observaciones y Pylint 10/10 en los tres módulos Python nuevos.

Se detectó que el motor no activaba los puertos publicados de servicios que solo estaban
en la red interna. Se resolvió con `acceso-local`, sin dar una red de salida a los procesos
de ms05, PostgreSQL, RabbitMQ ni mock. El acceso únicamente reenvía a los dos destinos
fijos descritos. La red `acceso` es la única red no interna de este proyecto.

Quedan para la fase siguiente las mediciones exhaustivas de aislamiento, los reinicios
como prueba de persistencia y cualquier prueba de consistencia financiera. Los volúmenes
están configurados, pero esta validación básica no certifica recuperación tras reinicios.

## Fase 5 — TF-13 a TF-21 reproducibles

Desde WSL y la raíz de ms05, sin iniciar procesos adicionales manualmente:

```bash
.venv/bin/python -m pruebas.tolerancia.integracion --reconstruir
```

El [ejecutor](./integracion.py) comprueba el nombre del proyecto, la red interna y las
etiquetas de sus volúmenes. Verifica las URLs del broker anterior si está en ejecución,
archiva logs, JSONL y estado antes de reconstruir una única vez la imagen compartida,
y recrea el entorno con los volúmenes existentes. No elimina recursos ni datos anteriores.
Usa un UUID de usuario nuevo por caso, siguiendo el procedimiento de escenarios limpios;
las órdenes históricas de otros usuarios no se incluyen en las aserciones de los casos.

El [agente QA](./agente_integracion.py) se ejecuta únicamente en ms05-web con los ajustes
Docker QA. Valida PostgreSQL, RabbitMQ, adaptador real y ambas URLs de Alpaca antes de
aceptar solicitudes JSONL del ejecutor. Reutiliza `preparar` y `publicar` de la utilidad
existente; no llama directamente a registrar/enviar órdenes ni inserta Inbox/Outbox.
La publicación ahora conserva el sobre exacto, para reproducir entregas idénticas.

Las evidencias se escriben por defecto en una carpeta fechada bajo
`/tmp/acciones-ud-aud186`, fuera del repositorio y del contexto de construcción Docker.
Incluyen `TF-13.json` a `TF-21.json`, `resultados.json`, configuración sin secretos,
etiquetas de volúmenes, logs y JSONL antes/después. No se imprimen logs extensos.
La carpeta se muestra al iniciar; cópiela si necesita conservarla después de limpiar `/tmp`.
No use como destino una carpeta versionada. `pruebas/tolerancia/evidencias/` está ignorada
como protección adicional, pero no se recomienda porque entraría en el contexto de construcción.

Para repetir casos sobre la imagen ya construida (sin reiniciar el mock), por ejemplo:

```bash
.venv/bin/python -m pruebas.tolerancia.integracion --casos 13 14 15
```

El ejecutor utiliza consultas periódicas cada 150 ms con límites definidos, en vez de
esperas fijas largas. TF-21 espera los reintentos reales de 2/4/8/16 s; no cambia sus
contadores ni adelanta artificialmente el reloj del trabajador. TF-17 detiene e inicia
solo el trabajador y contrasta los IDs y StartedAt de PostgreSQL, RabbitMQ y mock.

TF-15 exige que web, confirmación de publicación y recepción Inbox ocurran dentro del
95 % del timeout del cliente, contado desde una petición recién recibida por el mock.
Una petición del mock puede durar más que la espera del cliente: por eso no basta con
verla `en_curso`. Si no se acredita esa ventana, el caso se informa PARCIAL.
No se establece un SLA arbitrario para latencia web; se guardan códigos y duraciones.

TF-19 genera el Outbox por el endpoint real de sincronización de una orden conocida,
mientras el envío de otras órdenes bloquea el trabajador. Distingue creación, publicación
y presencia en `qa.evidencias`. La lectura de esa cola no hace ACK y cierra la conexión
para devolver los mensajes; no borra evidencias previas. Si se observa persistencia pero
publicación acoplada al bloqueo se informa PARCIAL, no Bulkhead completo.

Los fallos conocidos no se disfrazan como aprobaciones: TF-21 devuelve FALLIDA cuando
reproduce D-01. El programa termina con código 1 si existe un caso FALLIDA o NO EJECUTADA.
Revise `resultados.json` para diferenciar un defecto reproducido de una avería del entorno.
Al finalizar restaura modos normales y deja Docker en ejecución; conserva la inconsistencia
reproducida como evidencia, sin intentar arreglarla ni conciliarla.

Validaciones de esta fase:

```bash
.venv/bin/python -m ruff check pruebas/tolerancia/escenario.py pruebas/tolerancia/agente_integracion.py pruebas/tolerancia/integracion.py
PYTHONPATH=. .venv/bin/python -m pylint --django-settings-module=config.settings_qa pruebas/tolerancia/escenario.py pruebas/tolerancia/agente_integracion.py pruebas/tolerancia/integracion.py
.venv/bin/python manage.py test ejecucion.tests.test_tolerancia_alpaca ejecucion.tests.test_alpaca_mock ejecucion.tests.test_ordenes ejecucion.tests.test_consumidor_outbox --settings=config.settings_qa -v 1
```

Los resultados medidos de TF-13 a TF-21 se registran en
[AUD-186](../../docs/pruebas/AUD-186.md). No se comprueba la saga financiera ni se
añade un proceso de conciliación de saldos/posiciones.

La ejecución del 25-nov dejó **7 APROBADAS, TF-19 PARCIAL y TF-21 FALLIDA (D-01)**.
Las 56 pruebas previas conservaron sus 52 aprobaciones y cuatro fallos esperados.
