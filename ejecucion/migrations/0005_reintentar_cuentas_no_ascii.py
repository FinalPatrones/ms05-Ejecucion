"""Vuelve a PENDIENTE las cuentas que Alpaca rechazó por caracteres no ASCII.

La Broker API rechaza nombres y direcciones con tildes ("city must contain only
printable/visible/non-control ASCII characters"). Ahora ms05 los convierte a ASCII
antes de enviarlos, así que esas cuentas se reintentan.
"""
from django.db import migrations
from django.utils import timezone


def reencolar(apps, schema_editor):
    CuentaBroker = apps.get_model('ejecucion', 'CuentaBroker')
    CuentaBroker.objects.filter(estado='RECHAZADA', ultimo_error__icontains='ASCII').update(
        estado='PENDIENTE', intentos=0, ultimo_error='', proximo_intento_en=timezone.now())


class Migration(migrations.Migration):

    dependencies = [('ejecucion', '0004_reintentar_cuentas_sin_datos')]

    operations = [migrations.RunPython(reencolar, migrations.RunPython.noop)]
