"""Une las dos 0006 que llegaron en paralelo (12-nov): el PR #11 (precio stop) y el #10
(seguimiento de transferencias). No cambia nada en la base; solo deja una única hoja."""

from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ('ejecucion', '0006_orden_externa_precio_stop'),
        ('ejecucion', '0006_transferencias_seguimiento_y_rechazos'),
    ]

    operations = []
