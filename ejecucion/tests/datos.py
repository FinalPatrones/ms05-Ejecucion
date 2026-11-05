"""Datos de ejemplo compartidos por las pruebas."""

import uuid

from ejecucion.mensajeria.sobre import crear_sobre

DOCUMENTO = '123-45-6789'
FECHA_NACIMIENTO = '1990-01-15'


def datos_usuario(usuario_id=None, **cambios):
    datos = {
        'usuarioId': str(usuario_id or uuid.uuid4()),
        'correo': 'ana.perez@example.com',
        'telefono': '+573001234567',
        'nombres': 'Ana',
        'apellidos': 'Pérez',
        'fechaNacimiento': FECHA_NACIMIENTO,
        'documento': {'numero': DOCUMENTO, 'tipo': 'USA_SSN'},
        'paisCiudadania': 'USA',
        'direccion': {
            'lineas': ['20 N San Mateo Dr'],
            'ciudad': 'San Mateo',
            'estado': 'CA',
            'codigoPostal': '94401',
            'pais': 'USA',
        },
        'fuenteFondos': ['employment_income'],
        'acuerdos': [
            {'tipo': 'customer_agreement', 'firmadoEn': '2026-10-29T12:00:00Z', 'ip': '190.0.0.1'},
        ],
    }
    datos.update(cambios)
    return datos


def sobre_usuario_registrado(usuario_id=None, event_id=None, **cambios):
    sobre = crear_sobre('UsuarioRegistrado', datos_usuario(usuario_id, **cambios), event_id=event_id)
    sobre['productor'] = 'ms01'
    # Como lo deja leer_sobre: sobre plano más los datos en 'datos'.
    sobre['datos'] = datos_usuario(usuario_id=sobre['usuarioId'], **cambios)
    return sobre
