"""Tabla cuenta_broker: mapeo usuario ↔ cuenta en Alpaca (HU-08)."""
import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('ejecucion', '0001_inicial'),
    ]

    operations = [
        migrations.CreateModel(
            name='CuentaBroker',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('usuario_id', models.UUIDField(unique=True)),
                ('alpaca_account_id', models.UUIDField(blank=True, null=True, unique=True)),
                ('estado', models.CharField(choices=[('PENDIENTE', 'Pendiente de cuenta en custodio'), ('ACTIVA', 'Cuenta creada en el broker'), ('RECHAZADA', 'Datos rechazados por el broker')], default='PENDIENTE', max_length=10)),
                ('estado_alpaca', models.CharField(blank=True, max_length=40)),
                ('datos_registro', models.JSONField(blank=True, null=True)),
                ('intentos', models.PositiveIntegerField(default=0)),
                ('proximo_intento_en', models.DateTimeField(default=django.utils.timezone.now)),
                ('ultimo_error', models.TextField(blank=True)),
                ('creado_en', models.DateTimeField(auto_now_add=True)),
                ('actualizado_en', models.DateTimeField(auto_now=True)),
            ],
            options={
                'db_table': 'cuenta_broker',
                'indexes': [models.Index(fields=['estado', 'proximo_intento_en'], name='cuenta_pendientes_idx')],
            },
        ),
    ]
