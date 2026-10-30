"""Broker simulado para pruebas y desarrollo sin Alpaca."""

import uuid

from .puertos import ResultadoCreacion

MODOS = ('ok', '5xx', '4xx', '429')


class BrokerCuentasFalso:
    def __init__(self, modo='ok', estado_broker='SUBMITTED', retry_after=30):
        if modo not in MODOS:
            raise ValueError(f'modo debe ser uno de {MODOS}')
        self.modo = modo
        self.estado_broker = estado_broker
        self.retry_after = retry_after
        self.llamadas = []

    def crear_cuenta(self, datos):
        self.llamadas.append(datos)
        if self.modo == 'ok':
            return ResultadoCreacion.ok(str(uuid.uuid4()), self.estado_broker)
        if self.modo == '5xx':
            return ResultadoCreacion.reintentar('el broker respondió 503')
        if self.modo == '429':
            return ResultadoCreacion.reintentar('límite de peticiones del broker (429)', self.retry_after)
        return ResultadoCreacion.rechazado('identity.tax_id no es válido')
