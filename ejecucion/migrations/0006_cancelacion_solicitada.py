from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('ejecucion', '0005_reintentar_cuentas_no_ascii')]

    operations = [
        migrations.AddField(
            model_name='ordenexterna',
            name='cancelacion_solicitada',
            field=models.BooleanField(default=False),
        ),
    ]
