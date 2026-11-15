from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('ejecucion', '0009_alter_ordenexterna_estado'),
    ]

    operations = [
        migrations.AddField(
            model_name='ordenexterna',
            name='comisionista_id',
            field=models.UUIDField(blank=True, null=True),
        ),
    ]
