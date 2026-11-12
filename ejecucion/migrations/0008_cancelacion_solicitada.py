from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('ejecucion', '0007_fusion_0006')]

    operations = [
        migrations.AddField(
            model_name='ordenexterna',
            name='cancelacion_solicitada',
            field=models.BooleanField(default=False),
        ),
    ]
