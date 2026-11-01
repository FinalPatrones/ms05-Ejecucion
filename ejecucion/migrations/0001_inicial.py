"""Tablas inbox y outbox de eventos confiables (S3-03)."""
from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = []

    operations = [
        migrations.CreateModel(
            name='EventoInbox',
            fields=[
                ('event_id', models.UUIDField(primary_key=True, serialize=False)),
                ('tipo', models.CharField(max_length=100)),
                ('procesado_en', models.DateTimeField(auto_now_add=True)),
            ],
            options={'db_table': 'inbox'},
        ),
        migrations.CreateModel(
            name='EventoOutbox',
            fields=[
                ('event_id', models.UUIDField(primary_key=True, serialize=False)),
                ('tipo', models.CharField(max_length=100)),
                ('payload', models.JSONField()),
                ('creado_en', models.DateTimeField(auto_now_add=True)),
                ('publicado_en', models.DateTimeField(blank=True, null=True)),
            ],
            options={'db_table': 'outbox'},
        ),
        migrations.AddIndex(
            model_name='eventooutbox',
            index=models.Index(
                condition=models.Q(('publicado_en__isnull', True)),
                fields=['creado_en'],
                name='outbox_pendientes_idx',
            ),
        ),
    ]
