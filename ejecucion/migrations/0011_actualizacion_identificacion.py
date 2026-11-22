import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('ejecucion', '0010_ordenexterna_comisionista')]

    operations = [
        migrations.CreateModel(
            name='ActualizacionIdentificacion',
            fields=[
                ('evento_id', models.UUIDField(primary_key=True, serialize=False)),
                ('usuario_id', models.UUIDField()),
                ('version_datos', models.PositiveIntegerField()),
                ('origen', models.CharField(max_length=30)),
                ('campos', models.JSONField()),
                ('estado', models.CharField(
                    choices=[('PENDIENTE', 'Pendiente de actualización'),
                             ('POR_APERTURA', 'Corrección derivada al flujo de apertura'),
                             ('SINCRONIZADO', 'Actualización aceptada'),
                             ('RECHAZADO', 'Actualización rechazada'),
                             ('OBSOLETA', 'Existe una versión más reciente')],
                    default='PENDIENTE', max_length=20)),
                ('por_apertura', models.BooleanField(default=False)),
                ('intentos', models.PositiveIntegerField(default=0)),
                ('proximo_intento_en', models.DateTimeField(default=django.utils.timezone.now)),
                ('motivo', models.CharField(blank=True, max_length=300)),
                ('creado_en', models.DateTimeField(auto_now_add=True)),
                ('resuelto_en', models.DateTimeField(blank=True, null=True)),
            ],
            options={
                'db_table': 'actualizacion_identificacion',
                'indexes': [models.Index(
                    fields=['estado', 'proximo_intento_en'], name='identificacion_pendientes_idx')],
                'constraints': [
                    models.UniqueConstraint(fields=('usuario_id', 'version_datos'),
                                            name='identificacion_usuario_version'),
                    models.CheckConstraint(condition=models.Q(version_datos__gt=0),
                                           name='identificacion_version_positiva'),
                ],
            },
        ),
    ]
