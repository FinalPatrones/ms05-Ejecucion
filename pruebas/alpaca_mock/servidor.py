"""Alpaca Broker API ficticia, exclusivamente para QA local; sin conexiones externas."""

import argparse
import copy
import hashlib
import json
import math
import re
import socket
import threading
import time
import uuid
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

MODOS = ('ok', 'caido_503', 'caido_500', 'timeout', 'lento', 'rate_limit', 'aceptada_respuesta_perdida')
OPERACIONES = ('autenticacion', 'cuentas', 'crear_orden', 'consultar_orden', 'cancelar_orden')
PREDETERMINADA = {'modo': 'ok', 'latencia': 0.1, 'timeout': 11.0, 'retry_after': 3, 'veces': None}
RUTA_ORDEN = re.compile(r'^/v1/trading/accounts/([^/]+)/orders(?:(:by_client_order_id)|/([^/]+))?$')


def ahora():
    return datetime.now(UTC).isoformat()


def decimal_positivo(valor):
    numero = Decimal(str(valor))
    if not numero.is_finite() or numero <= 0:
        raise ValueError('Se requiere un decimal positivo')
    return numero


class EstadoMock:
    """El candado protege idempotencia, políticas, historial y escritura de JSONL."""

    # Las colecciones representan recursos independientes del escenario QA.
    # pylint: disable=too-many-instance-attributes

    def __init__(self, registro=None):
        self.candado = threading.RLock()
        self.registro = Path(registro) if registro else None
        self.generacion = 0
        self.politicas = {}
        self.cuentas = {}
        self.correos = {}
        self.ordenes = {}
        self.identificadores = {}
        self.llamadas = []

    def configurar(self, datos):
        operacion = datos.get('operacion')
        if operacion not in OPERACIONES:
            raise ValueError('operacion desconocida')
        politica = {**PREDETERMINADA, **self.politicas.get(operacion, {})}
        if set(datos) - set(PREDETERMINADA) - {'operacion'}:
            raise ValueError('Configuración desconocida')
        politica.update({k: v for k, v in datos.items() if k != 'operacion'})
        if politica['modo'] not in MODOS:
            raise ValueError('modo desconocido')
        if politica['modo'] == 'aceptada_respuesta_perdida' and operacion != 'crear_orden':
            raise ValueError('La respuesta perdida solo aplica a crear_orden')
        for campo in ('latencia', 'timeout'):
            valor = politica[campo]
            if isinstance(valor, bool) or not isinstance(valor, (int, float)) or not math.isfinite(valor) or valor < 0:
                raise ValueError(f'{campo} debe ser un número finito no negativo')
        for campo in ('veces', 'retry_after'):
            valor = politica[campo]
            if campo == 'veces' and valor is None:
                continue
            if isinstance(valor, bool) or not isinstance(valor, int) or valor < 0:
                raise ValueError(f'{campo} debe ser un entero no negativo')
        self.politicas[operacion] = politica

    def politica(self, operacion):
        with self.candado:
            politica = dict(self.politicas.get(operacion, PREDETERMINADA))
            if politica['veces'] == 0:
                politica['modo'] = 'ok'
            elif politica['veces'] is not None:
                self.politicas[operacion]['veces'] -= 1
            return politica

    def registrar(self, llamada):
        with self.candado:
            self.llamadas.append(llamada)

    def finalizar(self, llamada):
        if self.registro:
            with self.candado:
                self.registro.parent.mkdir(parents=True, exist_ok=True)
                with self.registro.open('a', encoding='utf-8') as archivo:
                    archivo.write(json.dumps(llamada, ensure_ascii=False) + '\n')

    def reiniciar(self):
        self.generacion += 1
        for estructura in (self.politicas, self.cuentas, self.correos, self.ordenes, self.identificadores):
            estructura.clear()
        self.llamadas.clear()


class ServidorMock(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, direccion=('127.0.0.1', 8765), registro=None):
        self.estado = EstadoMock(registro)
        super().__init__(direccion, Manejador)


class Manejador(BaseHTTPRequestHandler):
    # BaseHTTPRequestHandler exige do_GET/do_POST/do_DELETE y crea el contexto por petición.
    # pylint: disable=invalid-name,attribute-defined-outside-init
    server_version = 'AlpacaMock-QA/1.0'

    def log_message(self, _formato, *args):  # pylint: disable=arguments-differ
        """No registrar cuerpos, cabeceras, credenciales ni query strings."""

    def do_GET(self):  # noqa: N802
        self._atender()

    def do_POST(self):  # noqa: N802
        self._atender()

    def do_DELETE(self):  # noqa: N802
        self._atender()

    @property
    def estado(self):
        return self.server.estado

    def _json_entrada(self):
        longitud = int(self.headers.get('Content-Length', '0'))
        if longitud < 0 or longitud > 65536:
            raise ValueError('Cuerpo fuera del límite de 64 KiB')
        contenido = self.rfile.read(longitud)
        if self.ruta == '/v1/oauth2/token':
            # Se consume el formulario sin conservar sus valores.
            return {}
        datos = json.loads(contenido) if contenido else {}
        if not isinstance(datos, dict):
            raise ValueError('Se requiere un objeto JSON')
        return datos

    def _responder(self, codigo, cuerpo=None, cabeceras=None):
        contenido = json.dumps(cuerpo, ensure_ascii=False).encode() if cuerpo is not None else b''
        self.llamada['codigo_http'] = codigo
        try:
            self.send_response(codigo)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(contenido)))
            for clave, valor in (cabeceras or {}).items():
                self.send_header(clave, str(valor))
            self.end_headers()
            self.wfile.write(contenido)
            self.llamada['resultado'] = 'respondida'
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            self.llamada['resultado'] = 'cliente_desconectado'

    def _atender(self):
        inicio = time.monotonic()
        url = urlsplit(self.path)
        self.ruta = url.path
        self.query = parse_qs(url.query)
        self.coincidencia = RUTA_ORDEN.fullmatch(self.ruta)
        cuenta = self.coincidencia[1] if self.coincidencia else None
        self.llamada = {
            'timestamp_utc': ahora(), 'metodo': self.command,
            # Lista blanca: nunca almacenar una ruta arbitraria enviada por el cliente.
            'ruta': self._ruta_segura(), 'modo': 'ok', 'cuenta_id': cuenta,
            'client_order_id': None, 'codigo_http': None, 'resultado': 'en_curso',
            'duracion_ms': None, 'creada': False, 'ya_existia': False,
        }
        self.estado.registrar(self.llamada)
        try:
            datos = self._json_entrada()
            if self.ruta.startswith('/__control/'):
                self._control(datos)
            else:
                self._broker(datos)
        except (ValueError, TypeError, KeyError, InvalidOperation, UnicodeDecodeError):
            self._responder(400, {'message': 'Solicitud inválida; consulte el README del mock QA'})
        finally:
            self.llamada['duracion_ms'] = round((time.monotonic() - inicio) * 1000, 3)
            self.estado.finalizar(self.llamada)

    def _ruta_segura(self):
        controles = ('configuracion', 'llamadas', 'ordenes', 'ejecucion', 'reiniciar')
        if self.ruta in [f'/__control/{nombre}' for nombre in controles]:
            return self.ruta
        if self.coincidencia:
            return self.ruta
        if self.ruta == '/v1/oauth2/token' or re.fullmatch(r'/v1/accounts(?:/[^/]+)?', self.ruta):
            return self.ruta
        return '/ruta-no-soportada'

    def _control(self, datos):
        with self.estado.candado:
            if self.ruta == '/__control/configuracion' and self.command in ('GET', 'POST'):
                if self.command == 'POST':
                    self.estado.configurar(datos)
                self._responder(200, {op: dict(self.estado.politicas.get(op, PREDETERMINADA)) for op in OPERACIONES})
            elif self.ruta == '/__control/llamadas' and self.command == 'GET':
                self._responder(200, copy.deepcopy(self.estado.llamadas))
            elif self.ruta == '/__control/ordenes' and self.command == 'GET':
                self._responder(200, list(self.estado.ordenes.values()))
            elif self.ruta == '/__control/ejecucion' and self.command == 'POST':
                self._ejecutar(datos)
            elif self.ruta == '/__control/reiniciar' and self.command == 'POST':
                self.estado.reiniciar()
                self._responder(200, {'resultado': 'escenario_reiniciado'})
            else:
                self._responder(404, {'message': 'Control QA no encontrado'})

    def _ejecutar(self, datos):
        orden = self.estado.ordenes.get((datos['cuenta_id'], datos['order_id']))
        if orden is None:
            self._responder(404, {'message': 'order not found'})
            return
        cantidad = decimal_positivo(datos['filled_qty'])
        precio = decimal_positivo(datos['filled_avg_price'])
        if orden['status'] == 'canceled' or not Decimal(orden['filled_qty']) <= cantidad <= Decimal(orden['qty']):
            raise ValueError('Cantidad o estado incompatible')
        instante = ahora()
        orden.update(filled_qty=str(cantidad), filled_avg_price=str(precio), updated_at=instante,
                     status='filled' if cantidad == Decimal(orden['qty']) else 'partially_filled',
                     filled_at=instante if cantidad == Decimal(orden['qty']) else None)
        self._responder(200, orden)

    def _operacion(self):
        if self.ruta == '/v1/oauth2/token' and self.command == 'POST':
            return 'autenticacion'
        if re.fullmatch(r'/v1/accounts(?:/[^/]+)?', self.ruta) and self.command in ('GET', 'POST'):
            return 'cuentas'
        if self.coincidencia:
            if self.command == 'POST' and not (self.coincidencia[2] or self.coincidencia[3]):
                return 'crear_orden'
            if self.command == 'GET':
                return 'consultar_orden'
            if self.command == 'DELETE' and self.coincidencia[3]:
                return 'cancelar_orden'
        return None

    def _broker(self, datos):
        operacion = self._operacion()
        if operacion is None:
            self._responder(404, {'message': 'Ruta no implementada en el mock QA'})
            return
        with self.estado.candado:
            generacion = self.estado.generacion
            politica = self.estado.politica(operacion)
        modo = politica['modo']
        self.llamada['modo'] = modo
        if self.coincidencia:
            self.llamada['client_order_id'] = (datos.get('client_order_id') if self.command == 'POST'
                                               else self.query.get('client_order_id', [None])[0])
        if modo in ('timeout', 'lento'):
            time.sleep(politica['timeout'] if modo == 'timeout' else politica['latencia'])
        if modo == 'timeout':
            self._responder(504, {'message': 'Timeout simulado sin efectos'})
            return
        if modo in ('caido_503', 'caido_500', 'rate_limit'):
            codigo = {'caido_503': 503, 'caido_500': 500, 'rate_limit': 429}[modo]
            self._responder(codigo, {'message': 'Fallo simulado QA'},
                            {'Retry-After': politica['retry_after']} if codigo == 429 else None)
            return
        with self.estado.candado:
            if generacion != self.estado.generacion:
                self._responder(409, {'message': 'Escenario reiniciado durante la solicitud'})
                return
            if operacion == 'autenticacion':
                self._responder(200, {'access_token': 'token-ficticio-qa', 'token_type': 'Bearer', 'expires_in': 3600})
            elif operacion == 'cuentas':
                self._cuentas(datos)
            elif operacion == 'crear_orden':
                self._crear_orden(datos, modo)
            else:
                self._consultar_o_cancelar(operacion)

    def _cuentas(self, datos):
        if self.ruta == '/v1/accounts' and self.command == 'POST':
            correo = datos.get('contact', {}).get('email_address', '')
            if not isinstance(correo, str) or not correo:
                raise ValueError('Falta correo ficticio')
            # Solo se conserva el hash para deduplicar/buscar; nunca datos personales.
            clave = hashlib.sha256(correo.lower().encode()).hexdigest()
            if clave in self.estado.correos:
                self._responder(409, {'message': 'email address already exists'})
                return
            cuenta = {'id': str(uuid.uuid4()), 'status': 'ACTIVE'}
            self.estado.cuentas[cuenta['id']] = cuenta
            self.estado.correos[clave] = cuenta['id']
            self.llamada['cuenta_id'] = cuenta['id']
            self._responder(201, cuenta)
        elif self.ruta == '/v1/accounts' and self.command == 'GET':
            cuentas = list(self.estado.cuentas.values())
            if 'query' in self.query:
                clave = hashlib.sha256(self.query['query'][0].lower().encode()).hexdigest()
                identificador = self.estado.correos.get(clave)
                cuentas = [self.estado.cuentas[identificador]] if identificador else []
            self._responder(200, cuentas)
        elif self.command == 'GET':
            identificador = self.ruta.rsplit('/', 1)[1]
            self.llamada['cuenta_id'] = identificador
            cuenta = self.estado.cuentas.get(identificador)
            self._responder(200 if cuenta else 404, cuenta or {'message': 'account not found'})
        else:
            self._responder(404, {'message': 'Ruta no soportada'})

    def _crear_orden(self, datos, modo):
        cuenta = self.coincidencia[1]
        cliente = datos.get('client_order_id')
        if not isinstance(cliente, str) or not cliente or len(cliente) > 64:
            self._responder(422, {'message': 'client_order_id is required (1..64 characters)'})
            return
        if cuenta not in self.estado.cuentas:
            self._responder(404, {'message': 'account not found'})
            return
        clave = (cuenta, cliente)
        if clave in self.estado.identificadores:
            self.llamada['ya_existia'] = True
            self._responder(422, {'message': 'client_order_id must be unique'})
            return
        cantidad = decimal_positivo(datos['qty'])
        if (datos.get('side') not in ('buy', 'sell') or datos.get('type') not in ('market', 'limit', 'stop')
                or datos.get('time_in_force') != 'day' or not isinstance(datos.get('symbol'), str)
                or not datos['symbol']):
            raise ValueError('Orden no soportada')
        extra = {}
        for tipo, campo in (('limit', 'limit_price'), ('stop', 'stop_price')):
            if datos['type'] == tipo:
                extra[campo] = str(decimal_positivo(datos[campo]))
        orden = {'id': str(uuid.uuid4()), 'account_id': cuenta, 'client_order_id': cliente,
                 'symbol': datos['symbol'], 'qty': str(cantidad), 'side': datos['side'],
                 'type': datos['type'], 'time_in_force': 'day', 'status': 'accepted',
                 'filled_qty': '0', 'filled_avg_price': None, 'filled_at': None, 'updated_at': ahora(), **extra}
        self.estado.ordenes[(cuenta, orden['id'])] = orden
        self.estado.identificadores[clave] = orden['id']
        self.llamada['creada'] = True
        if modo == 'aceptada_respuesta_perdida':
            self.llamada['resultado'] = 'respuesta_perdida'
            self.close_connection = True
            self.connection.shutdown(socket.SHUT_RDWR)
            self.connection.close()
        else:
            self._responder(200, orden)

    def _consultar_o_cancelar(self, operacion):
        cuenta, por_cliente, identificador = self.coincidencia.groups()
        if cuenta not in self.estado.cuentas:
            self._responder(404, {'message': 'account not found'})
            return
        if por_cliente:
            cliente = self.query.get('client_order_id', [''])[0]
            identificador = self.estado.identificadores.get((cuenta, cliente))
        elif identificador is None:
            ordenes = [o for (c, _), o in self.estado.ordenes.items() if c == cuenta]
            filtro = self.query.get('status', ['open'])[0]
            if filtro not in ('all', 'open', 'closed'):
                raise ValueError('Filtro no soportado')
            if filtro != 'all':
                ordenes = [o for o in ordenes
                           if (o['status'] in ('accepted', 'partially_filled')) == (filtro == 'open')]
            self._responder(200, ordenes)
            return
        orden = self.estado.ordenes.get((cuenta, identificador))
        if orden is None:
            self._responder(404, {'message': 'order not found'})
            return
        self.llamada['client_order_id'] = orden['client_order_id']
        if operacion == 'cancelar_orden':
            if orden['status'] == 'filled':
                self._responder(422, {'message': 'order already filled'})
                return
            orden.update(status='canceled', updated_at=ahora())
            self._responder(204)
        else:
            self._responder(200, orden)


def main():
    parser = argparse.ArgumentParser(description='Mock Alpaca exclusivo de QA; use solo datos ficticios.')
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--puerto', type=int, default=8765)
    parser.add_argument('--registro', default='pruebas/alpaca_mock/evidencias/llamadas.jsonl')
    opciones = parser.parse_args()
    with ServidorMock((opciones.host, opciones.puerto), opciones.registro) as servidor:
        print(f'QA EXCLUSIVAMENTE: Alpaca ficticia en {servidor.server_address}; Ctrl+C para terminar.', flush=True)
        try:
            servidor.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
