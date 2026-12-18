import json
import os
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path

import extras_qmp as qmp


class ServidorQMP(threading.Thread):
    """QMP falso mínimo: saludo, capabilities, screendump con estado,
    send-key que cambia el estado, quit."""

    def __init__(self, ruta, error_para=None):
        super().__init__(daemon=True)
        self.ruta = ruta
        self.error_para = error_para
        self.estado = b'pantalla-A'
        self.srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.srv.bind(ruta)
        self.srv.listen(1)

    def run(self):
        conn, _ = self.srv.accept()
        f = conn.makefile('rwb')
        f.write(json.dumps({'QMP': {'version': {}}}).encode() + b'\n')
        f.flush()
        while True:
            linea = f.readline()
            if not linea:
                break
            pedido = json.loads(linea)
            nombre = pedido.get('execute')
            if self.error_para and nombre == self.error_para:
                respuesta = {'error': {'class': 'GenericError', 'desc': 'no'}, 'id': 'x'}
            elif nombre == 'screendump':
                with open(pedido['arguments']['filename'], 'wb') as g:
                    g.write(self.estado)
                respuesta = {'return': {}}
            elif nombre == 'send-key':
                self.estado = b'pantalla-B'
                respuesta = {'return': {}}
            elif nombre == 'quit':
                f.write(json.dumps({'return': {}}).encode() + b'\n')
                f.flush()
                break
            else:
                respuesta = {'return': {}}
            f.write(json.dumps(respuesta).encode() + b'\n')
            f.flush()
        f.close()
        self.srv.close()


class Qmp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ruta = os.path.join(self.tmp.name, 'q.s')

    def _cliente(self, **kw):
        s = ServidorQMP(self.ruta, **kw)
        s.start()
        return qmp.QMP(self.ruta, espera=5.0), s

    def test_handshake_screendump_tecla_y_quit(self):
        cliente, srv = self._cliente()
        ppm = os.path.join(self.tmp.name, 'p1.ppm')
        cliente.captura(ppm)
        self.assertEqual(Path(ppm).read_bytes(), b'pantalla-A')
        cliente.tecla(108)
        ppm2 = os.path.join(self.tmp.name, 'p2.ppm')
        cliente.captura(ppm2)
        self.assertEqual(Path(ppm2).read_bytes(), b'pantalla-B')
        cliente.apagar()
        srv.join(timeout=5)
        self.assertFalse(srv.is_alive())

    def test_error_en_comando_es_qmperror(self):
        cliente, _ = self._cliente(error_para='screendump')
        with self.assertRaises(qmp.QMPError):
            cliente.captura(os.path.join(self.tmp.name, 'x.ppm'))
        cliente.cerrar()

    def test_conexion_a_socket_inexistente(self):
        with self.assertRaises(qmp.QMPError):
            qmp.QMP(os.path.join(self.tmp.name, 'no-existe'), espera=2.0)

    def test_esperar_socket_desiste_con_proc_muerto(self):
        class Muerto:
            def poll(self):
                return 0
        self.assertIsNone(qmp.esperar_socket(self.ruta, 5, Muerto()))

    def test_esperar_socket_conecta_cuando_aparece(self):
        def despues():
            time.sleep(0.4)
            s = ServidorQMP(self.ruta)
            s.start()
        threading.Thread(target=despues, daemon=True).start()
        cliente = qmp.esperar_socket(self.ruta, 5)
        self.assertIsNotNone(cliente)
        cliente.cerrar()
