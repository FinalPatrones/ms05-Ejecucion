"""Vuelve a PENDIENTE las cuentas rechazadas por falta de datos.

Antes ms05 esperaba la identidad y la dirección dentro de ``UsuarioRegistrado`` y las
rechazaba ("falta el dato obligatorio"). Ahora las pide a ms01, así que se reintentan.
"""
from django.db import migrations
from django.utils import timezone


def reencolar(apps, schema_editor):
    CuentaBroker = apps.get_model('ejecucion', 'CuentaBroker')
    CuentaBroker.objects.filter(estado='RECHAZADA', ultimo_error__startswith='falta el dato obligatorio').update(
        estado='PENDIENTE', intentos=0, ultimo_error='', proximo_intento_en=timezone.now())


class Migration(migrations.Migration):

    dependencies = [('ejecucion', '0003_ordenes_transferencias')]

    operations = [migrations.RunPython(reencolar, migrations.RunPython.noop)]
