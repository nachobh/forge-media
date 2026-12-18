#!/usr/bin/env python3
"""Cliente QMP mínimo sobre socket unix: handshake, screendump, send-key, quit.

Solo se habla con el QEMU cuyo PID lanzamos nosotros; el socket vive en un
directorio privado 0700. Nada de pkill ni de tocar VMs ajenas.
"""
import json
import os
import socket


class QMPError(Exception):
    pass


class QMP:
    def __init__(self, ruta, espera=10.0):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(espera)
        try:
            self.sock.connect(ruta)
        except OSError as e:
            self.sock.close()
            raise QMPError('conexion:' + str(e))
        self.lector = self.sock.makefile('rb')
        self._seq = 0
        saludo = self._linea()
        if 'QMP' not in saludo:
            raise QMPError('saludo_ausente')
        self.ejecutar('qmp_capabilities')

    def _linea(self):
        datos = self.lector.readline()
        if not datos:
            raise QMPError('canal_cerrado')
        try:
            return json.loads(datos.decode('utf-8', 'replace'))
        except ValueError:
            raise QMPError('respuesta_no_json')

    def ejecutar(self, nombre, **argumentos):
        self._seq += 1
        ident = 'forge-%d' % self._seq
        pedido = {'execute': nombre}
        if argumentos:
            pedido['arguments'] = argumentos
        self.sock.sendall((json.dumps(pedido) + '\n').encode('utf-8'))
        for _ in range(100):
            respuesta = self._linea()
            if respuesta.get('event'):
                continue
            if respuesta.get('return') is not None:
                return respuesta['return']
            if 'error' in respuesta:
                raise QMPError('%s:%s' % (nombre, respuesta['error'].get('class', '?')))
        raise QMPError('respuesta_sin_id:' + nombre)

    def captura(self, ruta_ppm):
        self.ejecutar('screendump', filename=ruta_ppm)
        return ruta_ppm

    def tecla(self, codigo):
        # códigos Q_KEY_CODE_*: 108 = DOWN
        self.ejecutar('send-key', keys=[{'type': 'number', 'data': int(codigo)}])

    def apagar(self):
        try:
            self.ejecutar('quit')
        except (QMPError, OSError):
            pass
        self.cerrar()

    def cerrar(self):
        try:
            self.lector.close()
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass


def esperar_socket(ruta, segundos, proc=None):
    """Conecta en cuanto QEMU levante el socket; None si el plazo vence o QEMU
    murió antes (el serial puede seguir dando veredicto sin QMP)."""
    import time
    fin = time.monotonic() + segundos
    while time.monotonic() < fin:
        if proc is not None and proc.poll() is not None:
            return None
        if os.path.exists(ruta):
            try:
                return QMP(ruta, espera=5.0)
            except (QMPError, OSError):
                pass
        time.sleep(0.25)
    return None
