import hashlib
import json
import os
import pty
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import extras_comun as common

AQUI = os.path.dirname(os.path.abspath(__file__))


@unittest.skipUnless(os.environ.get('FORJA_LOOP') and os.geteuid() == 0,
                     'FORJA_LOOP=1 y root requeridos')
class LoopE2E(unittest.TestCase):
    """Ciclo real: imagen → loop 1 → relectura vía loop 2 sobre el mismo
    respaldo. Cubre frase de autorización, huella y montaje en bloques."""

    def _losetup(self, respaldo):
        r = subprocess.run(['losetup', '--find', '--show', respaldo],
                           capture_output=True, text=True, check=True)
        return r.stdout.strip()

    def test_grabar_y_releer_por_segundo_loop(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        img = os.path.join(tmp.name, 'prueba.iso')
        Path(img).write_bytes(os.urandom(4 << 20))
        inf = os.path.join(tmp.name, 'informe.json')
        Path(inf).write_text(json.dumps({
            'imagen': img, 'veredicto': 'arranque_verificado',
            'sha256': common.sha256_de(img)}), encoding='utf-8')
        respaldo = os.path.join(tmp.name, 'respaldo.img')
        Path(respaldo).write_bytes(b'\0' * (8 << 20))
        dev1 = self._losetup(respaldo)
        dev2 = None
        try:
            tam = os.stat(respaldo).st_size
            frase = 'GRABAR %s %d\n' % (os.path.basename(dev1), tam)
            maestro, esclavo = pty.openpty()
            proc = subprocess.Popen(
                [sys.executable, os.path.join(AQUI, 'extras_grabar.py'), 'grabar',
                 '--imagen', img, '--informe', inf, '--destino', dev1, '--json'],
                cwd=AQUI, stdin=esclavo, stdout=subprocess.PIPE, stderr=esclavo)
            os.close(esclavo)
            time.sleep(0.4)
            os.write(maestro, frase.encode())
            salida, _ = proc.communicate(timeout=120)
            self.assertEqual(proc.returncode, 0, salida.decode('utf-8', 'replace'))
            datos = json.loads(salida.decode())
            self.assertEqual(datos['relectura'], 'coincide')
            dev2 = self._losetup(respaldo)
            h = common.sha256_de(dev2)
            # el loop 2 ve el respaldo completo; comparar solo el área escrita
            with open(dev2, 'rb') as f:
                area = f.read(4 << 20)
            self.assertEqual(common.sha256_de(img), hashlib.sha256(area).hexdigest())
        finally:
            for dev in (dev2, dev1):
                if dev:
                    subprocess.run(['losetup', '-d', dev], capture_output=True)


if __name__ == '__main__':
    unittest.main()
