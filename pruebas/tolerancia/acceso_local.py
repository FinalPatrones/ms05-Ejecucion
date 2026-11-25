"""Acceso HTTP local a dos destinos fijos de QA; no es un proxy de propósito general."""

import threading
from contextlib import ExitStack
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

DESTINOS = {8000: ('ms05-web', 8000), 8765: ('alpaca-mock', 8765)}


class ConexionInterna(HTTPConnection):
    def connect(self):
        if (self.host, self.port) not in DESTINOS.values():
            raise ValueError('QA solo permite los dos destinos internos definidos')
        super().connect()


class AccesoLocal(ThreadingHTTPServer):
    daemon_threads = True


class ManejadorAcceso(BaseHTTPRequestHandler):
    # Nombres exigidos por BaseHTTPRequestHandler, sin registrar cabeceras ni cuerpos.
    # pylint: disable=invalid-name,arguments-differ
    def log_message(self, _formato, *args):
        pass

    def do_GET(self):  # noqa: N802
        self._reenviar()

    def do_POST(self):  # noqa: N802
        self._reenviar()

    def do_DELETE(self):  # noqa: N802
        self._reenviar()

    def _reenviar(self):
        url = urlsplit(self.path)
        if url.scheme or url.netloc or not self.path.startswith('/'):
            self.send_error(400, 'Solo se permiten rutas relativas de QA')
            return
        destino = DESTINOS[self.server.server_port]
        if destino[0] == 'ms05-web' and not (
            url.path == '/salud' or url.path.startswith('/interno/') or url.path == '/admin/broker/estado'
        ):
            self.send_error(404, 'Ruta fuera del acceso local de QA')
            return
        try:
            longitud = int(self.headers.get('Content-Length', '0'))
            if not 0 <= longitud <= 65536 or self.headers.get('Transfer-Encoding'):
                raise ValueError('Cuerpo no soportado')
        except ValueError:
            self.send_error(400, 'Cuerpo fuera del límite de QA')
            return
        cabeceras = {nombre: self.headers[nombre] for nombre in
                     ('Content-Type', 'X-Internal-Token', 'X-Usuario-Roles') if nombre in self.headers}
        conexion = ConexionInterna(*destino, timeout=15)
        try:
            # El destino nunca depende de path, Host, variables heredadas o redirecciones.
            conexion.request(self.command, self.path, self.rfile.read(longitud), cabeceras)
            respuesta = conexion.getresponse()
            cuerpo = respuesta.read()
            self.send_response(respuesta.status)
            for nombre in ('Content-Type', 'Retry-After', 'Location'):
                if respuesta.getheader(nombre):
                    self.send_header(nombre, respuesta.getheader(nombre))
            self.send_header('Content-Length', str(len(cuerpo)))
            self.end_headers()
            self.wfile.write(cuerpo)
        except (OSError, HTTPException):
            # No hay fallback ni seguimiento de Location.
            self.close_connection = True
        finally:
            conexion.close()


def main():
    with ExitStack() as pila:
        web = pila.enter_context(AccesoLocal(('0.0.0.0', 8000), ManejadorAcceso))
        alpaca = pila.enter_context(AccesoLocal(('0.0.0.0', 8765), ManejadorAcceso))
        hilo = threading.Thread(target=alpaca.serve_forever, daemon=True)
        hilo.start()
        print('QA: acceso local exclusivamente a ms05-web:8000 y alpaca-mock:8765', flush=True)
        try:
            web.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            alpaca.shutdown()
            hilo.join(timeout=2)


if __name__ == '__main__':
    main()
