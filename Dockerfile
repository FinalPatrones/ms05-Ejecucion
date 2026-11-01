# Imagen de producción: Django servido con gunicorn.
FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN chmod +x docker-entrypoint.sh \
    && useradd --system --uid 1001 app && chown -R app /app
USER app
EXPOSE 8000
# El entrypoint aplica migraciones (si MS05_MIGRAR=1) antes del comando.
ENTRYPOINT ["./docker-entrypoint.sh"]
CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "2"]
