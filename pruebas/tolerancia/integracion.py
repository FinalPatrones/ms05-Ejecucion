"""TF-13 a TF-21 desde WSL: Docker QA, HTTP real y evidencia local, sin Git."""

import argparse
import copy
import json
import select
import subprocess
import sys
import tempfile
import time
import uuid
from contextlib import ExitStack
from datetime import UTC, datetime
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

RAIZ = Path(__file__).resolve().parents[2]
DC = ['docker', 'compose', '-p', 'ms05-tolerancia-qa', '-f', 'pruebas/tolerancia/docker-compose.yml']
WEB = 'http://127.0.0.1:59115'
MOCK = 'http://127.0.0.1:59775'
ESPERADOS = {
    13: 'Web y consulta PostgreSQL responden durante 503.',
    14: 'Todos los mensajes confirmados quedan en Inbox y órdenes.',
    15: 'Publicación, recepción y web disponibles durante una llamada bloqueada del trabajador.',
    16: 'Recuperación temprana de todas las órdenes sin duplicación externa.',
    17: 'Pendiente durable y recuperación reiniciando exclusivamente el trabajador.',
    18: 'Redelivery idéntico y otro eventId no duplican la orden interna ni externa.',
    19: 'Evento durable y publicación independiente del bloqueo del trabajador.',
    20: 'Parcial 4 y total 10 producen deltas 4/6 una sola vez.',
    21: 'No rechazar definitivamente una aceptación ambigua; recuperar su vínculo externo.',
}


def ahora():
    return datetime.now(UTC).isoformat()


def fecha(texto):
    return datetime.fromisoformat(texto)


def exigir(condicion, mensaje):
    if not condicion:
        raise AssertionError(mensaje)


class SinRedirecciones(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Ejecutor:
    # Contexto explícito del caso y de sus evidencias; no es estado del negocio.
    # pylint: disable=too-many-instance-attributes,too-many-public-methods
    def __init__(self, carpeta):
        self.carpeta = carpeta
        self.carpeta.mkdir(parents=True, exist_ok=False)
        self.http = build_opener(ProxyHandler({}), SinRedirecciones())
        self.agente = None
        self.trabajador_detenido = False
        self.usuario = None
        self.cuenta = None
        self.eventos = []
        self.detalles = {}
        self.ultima = {}
        self.resultados = []
        self.conf = {}
        self.recursos = ExitStack()

    def comando(self, argumentos, archivo=None, timeout=90, obligatorio=True):
        if archivo:
            with (self.carpeta / archivo).open('w', encoding='utf-8') as salida:
                proceso = subprocess.run(DC + argumentos, cwd=RAIZ, text=True, stdout=salida,
                                         stderr=subprocess.STDOUT, timeout=timeout, check=False)
        else:
            proceso = subprocess.run(DC + argumentos, cwd=RAIZ, text=True, capture_output=True,
                                     timeout=timeout, check=False)
        if obligatorio and proceso.returncode:
            detalle = (proceso.stderr or f'Consulte {archivo}')[-1200:]
            raise RuntimeError(f'Docker falló ({proceso.returncode}): {detalle}')
        return proceso

    def guardar(self, nombre, datos):
        (self.carpeta / nombre).write_text(json.dumps(datos, default=str, ensure_ascii=False, indent=2),
                                         encoding='utf-8')

    def peticion(self, base, ruta, datos=None):
        exigir(base in (WEB, MOCK) and ruta.startswith('/') and not ruta.startswith('//'), 'Destino fuera de QA')
        inicio = ahora()
        reloj = time.monotonic()
        solicitud = Request(base + ruta, data=json.dumps(datos).encode() if datos is not None else None,
                            headers={'Content-Type': 'application/json', 'X-Internal-Token': 'qa-interno-ficticio'})
        try:
            respuesta = self.http.open(solicitud, timeout=8)
        except HTTPError as exc:
            respuesta = exc
        with respuesta:
            cuerpo = respuesta.read()
            resultado = {'inicio': inicio, 'fin': ahora(), 'codigo': respuesta.code,
                         'duracion_ms': round((time.monotonic() - reloj) * 1000, 3),
                         'cuerpo': json.loads(cuerpo) if cuerpo else None}
        return resultado

    def control(self, ruta, datos=None):
        respuesta = self.peticion(MOCK, '/__control/' + ruta, datos)
        exigir(respuesta['codigo'] == 200, f'Control del mock no disponible: {ruta}')
        return respuesta['cuerpo']

    def modo(self, modo, operacion='crear_orden', **opciones):
        self.control('configuracion', {'operacion': operacion, 'modo': modo, 'veces': None, **opciones})

    def normales(self):
        for operacion in ('autenticacion', 'cuentas', 'crear_orden', 'consultar_orden', 'cancelar_orden'):
            self.modo('ok', operacion)

    def preparar_entorno(self, reconstruir):
        config = json.loads(self.comando(['config', '--format', 'json']).stdout)
        exigir(config['name'] == 'ms05-tolerancia-qa', 'Nombre de proyecto incorrecto')
        exigir(config['networks']['qa']['internal'], 'La red de los servicios debe ser interna')
        volumenes = []
        for valor in config['volumes'].values():
            nombre = valor['name']
            exigir(nombre.startswith('ms05-tolerancia-qa_') and not valor.get('external'), 'Volumen ajeno a QA')
            inspeccion = subprocess.run(['docker', 'volume', 'inspect', nombre], capture_output=True,
                                        text=True, timeout=20, check=False)
            if inspeccion.returncode == 0:
                volumen = json.loads(inspeccion.stdout)[0]
                exigir(volumen['Labels'].get('com.docker.compose.project') == 'ms05-tolerancia-qa',
                       'Etiqueta de volumen ajena a QA')
                volumenes.append({'nombre': nombre, 'labels': volumen['Labels']})
            else:
                exigir('no such volume' in inspeccion.stderr.lower(), 'No se pudieron verificar los volúmenes')
        self.guardar('volumenes.json', volumenes)
        if self.comando(['ps', '--status', 'running', '-q', 'ms05-web']).stdout.strip():
            comprobacion = self.comando(['exec', '-T', 'ms05-web', 'python', '-c',
                "import json; from django.conf import settings as s; "
                "print(json.dumps({'broker':s.ALPACA_BASE_URL,'token':s.ALPACA_TOKEN_URL}))"])
            destinos = json.loads(comprobacion.stdout)
            exigir(destinos == {'broker': 'http://alpaca-mock:8765',
                                'token': 'http://alpaca-mock:8765/v1/oauth2/token'},
                   'El entorno anterior no apunta al mock')
            self.guardar('destinos-anteriores.json', destinos)
        # Se conservan datos/colas/volúmenes. Se archivan evidencias antes de recrear el mock.
        self.comando(['logs', '--no-color', '--tail=200'], 'logs-antes.txt', obligatorio=False)
        self.comando(['exec', '-T', 'alpaca-mock', 'cat', '/tmp/evidencias/llamadas.jsonl'],
                     'mock-antes.jsonl', obligatorio=False)
        self.comando(['exec', '-T', 'ms05-web', 'python', '-m', 'pruebas.tolerancia.escenario', 'estado'],
                     'estado-anterior.json', obligatorio=False)
        try:
            self.guardar('ordenes-mock-anteriores.json', self.control('ordenes'))
        except (OSError, AssertionError):
            self.guardar('ordenes-mock-anteriores.json',
                         {'observacion': 'Mock anterior no accesible; volumen conservado'})
        if reconstruir:
            print('Reconstruyendo QA; salida detallada en construccion.txt', flush=True)
            # Una única construcción de la imagen compartida evita seis exportaciones simultáneas.
            self.comando(['build', 'migrar'], 'construccion.txt', timeout=900)
            self.comando(['up', '-d', '--no-build', '--force-recreate'], 'arranque.txt', timeout=180)
        self.esperar(lambda: self.peticion(WEB, '/salud')['codigo'] == 200, 'Arranque web', limite=60)
        salida_error = self.recursos.enter_context((self.carpeta / 'agente.log').open('w', encoding='utf-8'))
        self.agente = self.recursos.enter_context(subprocess.Popen(
            DC + ['exec', '-T', 'ms05-web', 'python', '-m', 'pruebas.tolerancia.agente_integracion'],
            cwd=RAIZ, text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=salida_error, bufsize=1))
        self.conf = self.rpc('configuracion')
        exigir(self.conf['broker'] == 'http://alpaca-mock:8765', 'Broker incorrecto')
        exigir(self.conf['token'] == 'http://alpaca-mock:8765/v1/oauth2/token', 'OAuth2 incorrecto')
        self.guardar('configuracion-sin-secretos.json', self.conf)

    def rpc(self, accion, **datos):
        exigir(self.agente is not None and self.agente.poll() is None, 'Agente QA no disponible')
        self.agente.stdin.write(json.dumps({'accion': accion, **datos}) + '\n')
        self.agente.stdin.flush()
        if not select.select([self.agente.stdout], [], [], 15)[0]:
            raise TimeoutError('El agente QA no respondió en 15 s')
        linea = self.agente.stdout.readline()
        exigir(bool(linea), 'El agente terminó sin respuesta')
        respuesta = json.loads(linea)
        exigir(respuesta['ok'], respuesta.get('error', 'Fallo del agente'))
        return respuesta['datos']

    def esperar(self, funcion, descripcion, limite=15):
        fin = time.monotonic() + limite
        ultimo = None
        while time.monotonic() < fin:
            try:
                ultimo = funcion()
                if ultimo:
                    return ultimo
            except OSError:
                pass
            time.sleep(0.15)
        raise TimeoutError(f'{descripcion}: no se cumplió dentro de {limite} s (último: {str(ultimo)[:120]})')

    def publicar(self, numero=1):
        inicio = ahora()
        resultado = self.rpc('publicar', usuario=self.usuario, numero=numero)
        self.eventos.extend(resultado['publicados_confirmados'])
        self.detalles.setdefault('publicaciones', []).append({'inicio': inicio, 'fin': ahora(), **resultado})
        return resultado

    def consultar(self):
        self.ultima = self.rpc('consultar', usuario=self.usuario,
                               eventos=[evento['event_id'] for evento in self.eventos])
        return self.ultima

    def recibidas(self, numero):
        datos = self.consultar()
        return datos if len(datos['ordenes']) == numero and len(datos['inbox']) == numero else None

    def aceptadas(self, numero):
        datos = self.consultar()
        return datos if len(datos['ordenes']) == numero and all(
            orden['estado'] == 'ENVIADA' for orden in datos['ordenes']) else None

    def externas(self):
        return [orden for orden in self.control('ordenes') if orden['account_id'] == self.cuenta]

    def unicidad(self, numero):
        externas = self.externas()
        exigir(len(externas) == numero, 'Número de órdenes externas incorrecto')
        exigir(len({orden['client_order_id'] for orden in externas}) == numero, 'Clave externa duplicada')
        exigir({orden['client_order_id'] for orden in externas} ==
               {orden['orden_id'] for orden in self.consultar()['ordenes']}, 'IDs internos/externos diferentes')

    def ejecutar(self, externa_id, cantidad):
        return self.control('ejecucion', {'cuenta_id': self.cuenta, 'order_id': externa_id,
                                          'filled_qty': str(cantidad), 'filled_avg_price': '228.41'})

    def bloqueo(self, ids):
        presupuesto = self.conf['timeout']

        def buscar():
            for llamada in reversed(self.control('llamadas')):
                if (llamada['metodo'] == 'POST' and llamada['client_order_id'] in ids
                        and llamada['modo'] == 'timeout' and llamada['resultado'] == 'en_curso'
                        and (datetime.now(UTC) - fecha(llamada['timestamp_utc'])).total_seconds() < presupuesto * 0.35):
                    return llamada
            return None

        return self.esperar(buscar, 'Petición reciente bloqueada del trabajador', limite=12)

    def tf13(self):
        self.modo('caido_503')
        self.publicar()
        self.esperar(lambda: any(o['intentos'] >= 1 for o in self.consultar()['ordenes']), 'Primer 503')
        consultas = []
        for _ in range(3):
            consultas.extend([self.peticion(WEB, '/salud'),
                              self.peticion(WEB, f'/interno/cuentas/{self.usuario}')])
        self.detalles['consultas_web'] = consultas
        exigir(all(r['codigo'] == 200 for r in consultas), 'Web o PostgreSQL no respondieron 200')
        return 'APROBADA', 'Seis respuestas HTTP 200 durante 503; tiempos guardados.'

    def tf14(self):
        self.modo('caido_503')
        self.publicar(3)
        datos = self.esperar(lambda: self.recibidas(3), 'Recepción de tres órdenes')
        self.esperar(lambda: all(o['intentos'] >= 1 for o in self.consultar()['ordenes']), 'Intentos fallidos')
        self.detalles['recepcion'] = datos
        exigir(all(o['estado'] == 'POR_ENVIAR' for o in self.consultar()['ordenes']), 'Rechazo prematuro')
        return 'APROBADA', 'Tres publicaciones confirmadas, tres Inbox y tres órdenes pendientes.'

    def tf15(self):
        self.modo('timeout', timeout=max(4, self.conf['timeout'] * 4))
        self.publicar()
        llamada = self.bloqueo([e['orden_id'] for e in self.eventos])
        salud = self.peticion(WEB, '/salud')
        cuenta = self.peticion(WEB, f'/interno/cuentas/{self.usuario}')
        publicacion = self.publicar(2)
        datos = self.esperar(lambda: self.recibidas(3), 'Recepción durante timeout')
        limite = fecha(llamada['timestamp_utc']).timestamp() + self.conf['timeout'] * 0.95
        temporal = {'llamada': llamada, 'presupuesto_cliente_s': self.conf['timeout'],
                    'salud': salud, 'consulta_db': cuenta, 'publicacion': publicacion,
                    'fin_publicacion': self.detalles['publicaciones'][-1]['fin'], 'recepcion': datos}
        self.detalles['solapamiento'] = temporal
        exigir(salud['codigo'] == cuenta['codigo'] == 200, 'Indisponibilidad web durante timeout')
        fines = [fecha(r['fin']).timestamp() for r in (salud, cuenta)]
        fines += [fecha(temporal['fin_publicacion']).timestamp()]
        fines += [fecha(fila['procesado_en']).timestamp() for fila in datos['inbox']]
        if max(fines) >= limite:
            return 'PARCIAL', 'Operaciones disponibles; no se acreditó todo el solapamiento dentro del timeout.'
        return 'APROBADA', 'Web, PostgreSQL, publicación e Inbox dentro del timeout; aislamiento entre procesos.'

    def tf16(self):
        self.modo('caido_503')
        self.publicar(3)
        self.esperar(lambda: len(self.consultar()['ordenes']) == 3 and
                     all(o['intentos'] >= 1 for o in self.ultima['ordenes']), 'Tres fallos iniciales')
        self.detalles['antes_recuperar'] = self.consultar()
        self.modo('ok')
        self.esperar(lambda: self.aceptadas(3), 'Recuperación temprana')
        self.unicidad(3)
        return 'APROBADA', 'Las tres órdenes se recuperaron; una orden externa por ID interno.'

    def procesos_datos(self):
        ids = self.comando(['ps', '-q', 'postgres', 'rabbit', 'alpaca-mock']).stdout.split()
        proceso = subprocess.run(['docker', 'inspect', *ids], capture_output=True, text=True,
                                 timeout=20, check=True)
        return {dato['Name']: {'id': dato['Id'], 'inicio': dato['State']['StartedAt']}
                for dato in json.loads(proceso.stdout)}

    def tf17(self):
        self.modo('caido_503')
        self.publicar()
        self.esperar(lambda: any(o['intentos'] >= 1 for o in self.consultar()['ordenes']), 'Orden pendiente')
        self.detalles['antes_detener'] = self.consultar()
        procesos = self.procesos_datos()
        self.comando(['stop', 'ms05-trabajador'], timeout=30)
        self.trabajador_detenido = True
        estable = self.consultar()
        exigir(estable['ordenes'][0]['estado'] == 'POR_ENVIAR', 'Se agotaron intentos antes de detener')
        exigir(self.consultar() == estable, 'Estado no estable con trabajador detenido')
        self.detalles['persistido_detenido'] = estable
        self.modo('ok')
        self.comando(['start', 'ms05-trabajador'])
        self.trabajador_detenido = False
        self.esperar(lambda: self.aceptadas(1), 'Recuperación tras reinicio', limite=25)
        exigir(self.procesos_datos() == procesos, 'PostgreSQL, RabbitMQ o mock fueron reiniciados')
        self.unicidad(1)
        self.detalles['procesos_datos_sin_reinicio'] = procesos
        return 'APROBADA', 'Pendiente persistida y recuperada; solo se detuvo/inició el trabajador.'

    def tf18(self):
        self.publicar()
        self.esperar(lambda: self.aceptadas(1), 'Aceptación inicial')
        mismo = self.eventos[0]['sobre']
        nuevo = copy.deepcopy(mismo)
        nuevo['eventId'] = str(uuid.uuid4())
        repetidos = self.rpc('republicar', sobres=[mismo, nuevo])
        self.eventos.extend(repetidos)
        self.esperar(lambda: len(self.consultar()['inbox']) == 2, 'Deduplicación de redelivery')
        exigir(len(self.ultima['ordenes']) == 1, 'Orden interna duplicada')
        self.unicidad(1)
        return 'APROBADA', 'Tres entregas: dos eventId únicos, una orden interna y una externa.'

    def tf19(self):
        self.publicar()
        aceptada = self.esperar(lambda: self.aceptadas(1), 'Orden para producir Outbox')['ordenes'][0]
        self.modo('timeout', timeout=max(4, self.conf['timeout'] * 4))
        self.publicar(4)
        bloqueadores = [e['orden_id'] for e in self.eventos[1:]]
        llamada = self.bloqueo(bloqueadores)
        self.ejecutar(aceptada['alpaca_order_id'], 4)
        sincronizacion = self.peticion(WEB, f"/interno/ordenes/{aceptada['orden_id']}/estado-externo")
        exigir(sincronizacion['codigo'] == 200, 'El flujo real no pudo registrar la ejecución parcial')
        pendiente = self.consultar()
        eventos = [e for e in pendiente['outbox'] if e['tipo'] == 'OrdenEjecucionParcial']
        exigir(len(eventos) == 1, 'No se generó exactamente un evento real de ejecución')
        self.detalles['durante_bloqueo'] = {'llamada': llamada, 'snapshot': pendiente, 'http': sincronizacion}
        estaba_pendiente = eventos[0]['publicado_en'] is None
        self.modo('ok')
        self.esperar(lambda: self.consultar()['outbox'][0]['publicado_en'], 'Publicación del Outbox', limite=25)
        publicado = self.ultima['outbox'][0]
        cola = self.rpc('cola')
        exigir(any(e['eventId'] == publicado['event_id'] for e in cola), 'Evento no recibido en cola QA')
        self.detalles['publicacion'] = publicado
        self.detalles['recibido_en_cola_qa'] = publicado['event_id']
        self.detalles['retraso_s'] = (fecha(publicado['publicado_en']) - fecha(publicado['creado_en'])).total_seconds()
        if estaba_pendiente:
            return 'PARCIAL', 'Evento durable y recibido en RabbitMQ; publicación acoplada al trabajador bloqueado.'
        return 'APROBADA', 'Evento creado y publicado sin retraso observable en esta ejecución.'

    def tf20(self):
        self.publicar()
        orden = self.esperar(lambda: self.aceptadas(1), 'Aceptación')['ordenes'][0]
        self.ejecutar(orden['alpaca_order_id'], 4)
        self.esperar(lambda: self.consultar()['ordenes'][0]['cantidad_ejecutada'] == '4.000000', 'Parcial de cuatro')
        self.modo('caido_503', operacion='consultar_orden')
        self.esperar(lambda: any(f['cuenta_id'] == self.cuenta and f['metodo'] == 'GET' and f['codigo_http'] == 503
                                for f in self.control('llamadas')), 'Consulta externa fallida')
        exigir(self.consultar()['ordenes'][0]['cantidad_ejecutada'] == '4.000000', 'Se perdió el parcial')
        self.modo('ok', operacion='consultar_orden')
        self.ejecutar(orden['alpaca_order_id'], 10)
        self.esperar(lambda: self.consultar()['ordenes'][0]['estado'] == 'EJECUTADA', 'Total acumulado de diez')
        for _ in range(2):
            exigir(self.peticion(WEB, f"/interno/ordenes/{orden['orden_id']}/estado-externo")['codigo'] == 200,
                   'No se pudo repetir la sincronización')
        eventos = self.consultar()['outbox']
        exigir([e['tipo'] for e in eventos] == ['OrdenEjecucionParcial', 'OrdenEjecutada'], 'Eventos duplicados')
        exigir([e['payload']['cantidadEjecutada'] for e in eventos] == ['4', '6'], 'Deltas incorrectos')
        exigir([e['payload']['cantidadAcumulada'] for e in eventos] == ['4', '10'], 'Acumulados incorrectos')
        return 'APROBADA', 'Parcial 4 y total 10; dos eventos con deltas 4/6, sin duplicados tras consultas repetidas.'

    def tf21(self):
        self.modo('caido_503')
        self.publicar()
        self.esperar(lambda: self.consultar()['ordenes'] and self.ultima['ordenes'][0]['intentos'] ==
                     self.conf['intentos_maximos'] - 1, 'Penúltimo intento', limite=40)
        self.detalles['antes_ultimo_intento'] = self.consultar()
        self.modo('aceptada_respuesta_perdida', veces=1)
        self.esperar(lambda: self.consultar()['ordenes'][0]['estado'] == 'FALLIDA',
                     'Aceptación perdida final', limite=25)
        self.modo('ok')
        externa = self.externas()
        exigir(len(externa) == 1 and externa[0]['status'] == 'accepted', 'No se reprodujo la aceptación ambigua')
        orden = self.ultima['ordenes'][0]
        consulta = self.peticion(WEB, f"/interno/ordenes/{orden['orden_id']}/estado-externo")
        self.detalles['consulta_sin_vinculo'] = consulta
        self.detalles['estado_externo'] = externa
        # Dos vueltas como mínimo de la ventana de observación, con consultas periódicas.
        inicio = time.monotonic()
        self.esperar(lambda: time.monotonic() - inicio >= 2.2 and self.consultar(), 'Observación posterior', limite=6)
        datos = self.consultar()
        recuperada = datos['ordenes'][0]['estado'] in ('ENVIADA', 'PARCIAL', 'EJECUTADA')
        rechazos = [e for e in datos['outbox'] if e['tipo'] == 'OrdenRechazada']
        if not recuperada and rechazos:
            return 'FALLIDA', 'D-01 reproducido: FALLIDA y rechazo ENVIO pese a accepted externa; consulta interna 409.'
        exigir(recuperada and not rechazos, 'Estado ambiguo distinto del defecto conocido; revisar evidencia')
        return 'APROBADA', 'El resultado ambiguo se recuperó sin rechazo definitivo.'

    def caso(self, numero):
        self.usuario = str(uuid.uuid4())
        self.cuenta = None
        self.eventos, self.detalles, self.ultima = [], {}, {}
        resultado = {'caso': f'TF-{numero}', 'esperado': ESPERADOS[numero], 'inicio': ahora(), 'usuario': self.usuario}
        try:
            self.normales()
            self.cuenta = self.rpc('preparar', usuario=self.usuario)['cuenta_mock']['id']
            resultado['estado'], resultado['observado'] = getattr(self, f'tf{numero}')()
        except (AssertionError, TimeoutError) as exc:
            resultado.update(estado='FALLIDA', observado=str(exc))
        except (OSError, RuntimeError, ValueError) as exc:
            resultado.update(estado='NO EJECUTADA', observado=f'{type(exc).__name__}: {exc}')
        finally:
            if self.trabajador_detenido:
                self.comando(['start', 'ms05-trabajador'])
                self.trabajador_detenido = False
            resultado.update(fin=ahora(), detalles=self.detalles, publicaciones=self.eventos)
            try:
                resultado['snapshot_final'] = self.consultar()
                resultado['externas'] = self.externas()
                resultado['llamadas'] = [f for f in self.control('llamadas') if f['cuenta_id'] == self.cuenta]
                self.normales()
            except (OSError, AssertionError, TimeoutError) as exc:
                resultado['error_cierre'] = str(exc)
            self.guardar(f'TF-{numero}.json', resultado)
            self.resultados.append(resultado)
            self.guardar('resultados.json', self.resultados)
            print(f"TF-{numero}: {resultado['estado']} — {resultado['observado']}", flush=True)

    def cerrar(self):
        if self.agente:
            self.agente.stdin.close()
            self.agente.wait(timeout=10)
            self.agente.stdout.close()
        self.recursos.close()
        self.comando(['logs', '--no-color', '--tail=500'], 'logs-despues.txt', obligatorio=False)
        self.comando(['exec', '-T', 'alpaca-mock', 'cat', '/tmp/evidencias/llamadas.jsonl'],
                     'mock-despues.jsonl', obligatorio=False)


def main():
    parser = argparse.ArgumentParser(description='TF-13..TF-21, exclusivamente Docker local de QA')
    parser.add_argument('--reconstruir', action='store_true', help='Archivar y reconstruir la imagen QA actual')
    parser.add_argument('--casos', nargs='+', type=int, choices=range(13, 22), default=list(range(13, 22)))
    parser.add_argument('--evidencias', type=Path, default=Path(tempfile.gettempdir()) / 'acciones-ud-aud186')
    opciones = parser.parse_args()
    carpeta = opciones.evidencias / datetime.now(UTC).strftime('fase5-%Y%m%dT%H%M%S-%f')
    ejecutor = Ejecutor(carpeta)
    print(f'Evidencias locales: {carpeta}', flush=True)
    try:
        ejecutor.preparar_entorno(opciones.reconstruir)
        for numero in opciones.casos:
            ejecutor.caso(numero)
    finally:
        ejecutor.cerrar()
    # Los defectos reproducidos no se convierten en aprobaciones ni expectedFailure.
    return int(any(r['estado'] in ('FALLIDA', 'NO EJECUTADA') for r in ejecutor.resultados))


if __name__ == '__main__':
    sys.exit(main())
