import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest import mock

import extras_comun as common
import extras_grabar as g


def informe_qemu(ruta, veredicto='arranque_verificado', sha=None):
    return {'imagen': ruta, 'como': 'cd', 'arch': 'x86_64',
            'veredicto': veredicto, 'sha256': sha or common.sha256_de(ruta)}


class Grabar(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.td = self.tmp.name
        self.img = os.path.join(self.td, 'fuente.iso')
        Path(self.img).write_bytes(os.urandom(4096))
        self.inf = os.path.join(self.td, 'informe.json')
        self.dest = os.path.join(self.td, 'destino.img')
        Path(self.dest).write_bytes(b'\0' * 4096)

    def _informe(self, cuerpo):
        Path(self.inf).write_text(json.dumps(cuerpo), encoding='utf-8')

    def _run(self, extra=None):
        argv = ['grabar', '--imagen', self.img, '--informe', self.inf,
                '--destino', self.dest] + (extra or [])
        buf = StringIO()
        with redirect_stdout(buf), redirect_stderr(buf):
            rc = g.main(argv)
        return rc, buf.getvalue()

    def test_ciclo_completo_coincide(self):
        self._informe(informe_qemu(self.img))
        rc, texto = self._run(['--json'])
        self.assertEqual(rc, 0, texto)
        datos = json.loads(texto)
        self.assertEqual(datos['relectura'], 'coincide')
        self.assertEqual(Path(self.dest).read_bytes(), Path(self.img).read_bytes())

    def test_informe_de_matriz_aprobado(self):
        self._informe({'version': 1, 'casos': [
            {'id': 'c1', 'imagen': self.img, 'rc': 0, 'sha256': common.sha256_de(self.img),
             'veredicto': 'arranque_verificado'}], 'resumen': {}, 'rc': 0})
        rc, _ = self._run()
        self.assertEqual(rc, 0)

    def test_informe_obsoleto_no_escribe(self):
        self._informe(informe_qemu(self.img, sha='f' * 64))
        rc, _ = self._run()
        self.assertEqual(rc, 2)
        self.assertEqual(Path(self.dest).read_bytes(), b'\0' * 4096)

    def test_informe_negativo_no_escribe(self):
        self._informe(informe_qemu(self.img, veredicto='fallo_de_arranque'))
        rc, _ = self._run()
        self.assertEqual(rc, 2)

    def test_informe_sin_formato_conocido(self):
        self._informe({'cualquier': 'cosa'})
        rc, _ = self._run()
        self.assertEqual(rc, 2)

    def test_destino_corto(self):
        Path(self.dest).write_bytes(b'\0' * 10)
        self._informe(informe_qemu(self.img))
        rc, _ = self._run()
        self.assertEqual(rc, 2)

    def test_origen_es_destino(self):
        self._informe(informe_qemu(self.img))
        argv = ['grabar', '--imagen', self.img, '--informe', self.inf, '--destino', self.img]
        buf = StringIO()
        with redirect_stdout(buf), redirect_stderr(buf):
            rc = g.main(argv)
        self.assertEqual(rc, 2)

    def test_destino_montado(self):
        self._informe(informe_qemu(self.img))
        with mock.patch.object(g, 'ocupado_por_mountinfo', lambda ruta, **kw: True):
            rc, _ = self._run()
        self.assertEqual(rc, 2)

    def test_fuente_alterada_es_inconcluyente(self):
        self._informe(informe_qemu(self.img))
        original = common.sha256_de(self.img)
        # primer hash ok; el re-hash final devuelve otro valor
        with mock.patch.object(g.common, 'sha256_de', side_effect=[original, 'a' * 64]):
            rc, _ = self._run()
        self.assertEqual(rc, 3)

    def test_relectura_difiere_es_negativo(self):
        self._informe(informe_qemu(self.img))
        with mock.patch.object(g, 'releer', lambda ruta, size: 'e' * 64):
            rc, _ = self._run()
        self.assertEqual(rc, 1)

    def test_dry_run(self):
        self._informe(informe_qemu(self.img))
        rc, texto = self._run(['--dry-run'])
        self.assertEqual(rc, 0)
        self.assertIn('Plan: ', texto)
        self.assertNotEqual(Path(self.dest).read_bytes(), Path(self.img).read_bytes())

    def test_ocupado_por_mountinfo_sintetico(self):
        fake = os.path.join(self.td, 'mountinfo')
        Path(fake).write_text(
            '36 25 7:0 / /mnt rw,relatime - iso9660 /dev/loop0 ro\n', encoding='utf-8')
        self.assertTrue(g.ocupado_por_mountinfo('/dev/loop0', fake))
        self.assertFalse(g.ocupado_por_mountinfo('/dev/loop9', fake))


if __name__ == '__main__':
    unittest.main()
