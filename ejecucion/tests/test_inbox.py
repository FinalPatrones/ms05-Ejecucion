import uuid

from django.test import TestCase

from ejecucion.mensajeria.sobre import SobreInvalido
from ejecucion.models import CuentaBroker, InboxEvento
from ejecucion.servicios.cuentas import registrar_usuario

from .datos import sobre_usuario_registrado


class RegistrarUsuarioTests(TestCase):
    def test_crea_cuenta_pendiente(self):
        sobre = sobre_usuario_registrado()

        self.assertTrue(registrar_usuario(sobre))

        cuenta = CuentaBroker.objects.get()
        self.assertEqual(str(cuenta.usuario_id), sobre['datos']['usuarioId'])
        self.assertEqual(cuenta.estado, CuentaBroker.Estado.PENDIENTE)
        self.assertIsNone(cuenta.alpaca_account_id)
        self.assertEqual(cuenta.datos_registro, sobre['datos'])

    def test_mensaje_duplicado_crea_una_sola_cuenta(self):
        sobre = sobre_usuario_registrado()

        self.assertTrue(registrar_usuario(sobre))
        self.assertFalse(registrar_usuario(sobre))

        self.assertEqual(InboxEvento.objects.count(), 1)
        self.assertEqual(CuentaBroker.objects.count(), 1)

    def test_otro_evento_del_mismo_usuario_no_duplica_la_cuenta(self):
        usuario = uuid.uuid4()
        registrar_usuario(sobre_usuario_registrado(usuario))
        registrar_usuario(sobre_usuario_registrado(usuario))

        self.assertEqual(InboxEvento.objects.count(), 2)
        self.assertEqual(CuentaBroker.objects.count(), 1)

    def test_usuario_id_invalido(self):
        sobre = sobre_usuario_registrado(usuarioId='no-es-uuid')
        with self.assertRaises(SobreInvalido):
            registrar_usuario(sobre)
        self.assertFalse(InboxEvento.objects.exists())
