#!/bin/sh
# Entrypoint de ms05. Aplica las migraciones (tablas inbox/outbox en db01) y
# luego ejecuta el comando recibido (gunicorn web o el consumidor de eventos).
set -e

# Solo el servidor web aplica migraciones, para no correrlas en paralelo desde
# el consumidor. Se activa con MS05_MIGRAR=1 (lo pone el servicio web en inf04).
if [ "${MS05_MIGRAR:-0}" = "1" ]; then
  echo "ms05: aplicando migraciones…"
  python manage.py migrate --noinput
fi

exec "$@"
