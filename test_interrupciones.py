import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import extras_comun as common

AQUI = os.path.dirname(os.path.abspath(__file__))


class Interrupciones(unittest.TestCase):
    """Señales durante la escritura: rc 3, sin residuos, destino parcial."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.td = self.tmp.name
        self.img = os.path.join(self.td, 'grande.iso')
        Path(self.img).write_bytes(os.urandom(8 << 20))
        self.inf = os.path.join(self.td, 'informe.json')
        Path(self.inf).write_text(json.dumps({
            'imagen': self.img, 'veredicto': 'arranque_verificado',
            'sha256': common.sha256_de(self.img)}), encoding='utf-8')
        self.dest = os.path.join(self.td, 'destino.img')
        Path(self.dest).write_bytes(b'\0' * (8 << 20))

    def _lanzar_y_interrumpir(self, senal):
        env = dict(os.environ, FORJA_GRABAR_DELAY_MS='40')
        t0 = os.stat(self.dest).st_mtime_ns
        proc = subprocess.Popen(
            [sys.executable, os.path.join(AQUI, 'extras_grabar.py'), 'grabar',
             '--imagen', self.img, '--informe', self.inf, '--destino', self.dest],
            cwd=AQUI, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        # En placas lentas el arranque de Python supera cualquier sleep fijo:
        # se señala en cuanto el destino recibe el primer byte escrito, lo que
        # garantiza handler instalado y escritura en curso.
        limite = time.monotonic() + 90
        while time.monotonic() < limite:
            if os.stat(self.dest).st_mtime_ns > t0:
                break
            if proc.poll() is not None:
                _, err = proc.communicate(timeout=10)
                self.fail('el proceso murió antes de escribir: '
                          + err.decode('utf-8', 'replace'))
            time.sleep(0.05)
        else:
            proc.kill()
            self.fail('la escritura nunca comenzó')
        proc.send_signal(senal)
        salida, _ = proc.communicate(timeout=60)
        return proc.returncode, salida

    def test_sigterm_interrumpe_sin_residuos(self):
        rc, salida = self._lanzar_y_interrumpir(signal.SIGTERM)
        self.assertEqual(rc, 3, salida.decode('utf-8', 'replace'))
        self._sin_residuos()

    def test_sighup_interrumpe(self):
        rc, _ = self._lanzar_y_interrumpir(signal.SIGHUP)
        self.assertEqual(rc, 3)
        self._sin_residuos()

    def test_sigint_interrumpe(self):
        rc, _ = self._lanzar_y_interrumpir(signal.SIGINT)
        self.assertEqual(rc, 3)
        self._sin_residuos()

    def _sin_residuos(self):
        esperados = {os.path.basename(p) for p in
                     (self.img, self.inf, self.dest)}
        reales = set(os.listdir(self.td))
        self.assertEqual(reales, esperados)


if __name__ == '__main__':
    unittest.main()
