from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('ejecucion', '0005_reintentar_cuentas_no_ascii')]

    operations = [
        migrations.AddField(
            model_name='ordenexterna',
            name='precio_stop',
            field=models.DecimalField(blank=True, decimal_places=4, max_digits=18, null=True),
        ),
    ]