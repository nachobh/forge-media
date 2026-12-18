import json
import os
import stat
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest import mock

import extras_matriz as m
from test_multiboot import iso_sintetica
from test_qemu import CORPUS, stub


class Matriz(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.td = self.tmp.name
        self.iso = os.path.join(self.td, 'a.iso')
        Path(self.iso).write_bytes(iso_sintetica())
        self.salida = os.path.join(self.td, 'out')
        os.mkdir(self.salida)

    def _casos(self, casos):
        ruta = os.path.join(self.td, 'casos.json')
        Path(ruta).write_text(json.dumps(casos), encoding='utf-8')
        return ruta

    def _run(self, argv, binario=None):
        buf = StringIO()
        with mock.patch.object(m.common, 'disponible',
                               lambda n: binario if n == 'qemu-system-x86_64' else None):
            with redirect_stdout(buf), redirect_stderr(buf):
                rc = m.main(list(argv))
        return rc, buf.getvalue()

    def _informe(self):
        return json.loads(Path(os.path.join(self.salida, 'informe.json')).read_text(encoding='utf-8'))

    def test_dry_run(self):
        ruta = self._casos([{'id': 'c1', 'imagen': self.iso, 'segundos': 10}])
        rc, texto = self._run(['matriz', '--casos', ruta, '--dry-run'])
        self.assertEqual(rc, 0)
        self.assertIn('Plan: ', texto)
        self.assertIn('qemu-system-x86_64', texto)

    def test_todos_verdes(self):
        verde = stub(self.td, 'qemu-vert', 'echo "Boot Menu"; echo "  Debian"; echo "  Alpine"')
        ruta = self._casos([
            {'id': 'bueno', 'imagen': self.iso, 'segundos': 10,
             'titulo': 'Boot Menu', 'etiquetas': ['Debian', 'Alpine']},
            {'id': 'malo', 'imagen': self.iso, 'segundos': 10,
             'titulo': 'Boot Menu', 'etiquetas': ['Debian']},
        ])
        rc, _ = self._run(['matriz', '--casos', ruta, '--salida', self.salida], binario=verde)
        self.assertEqual(rc, 0)
        informe = self._informe()
        self.assertEqual(informe['resumen']['verdes'], 2)

    def test_panic_es_negativo_global(self):
        malo = stub(self.td, 'qemu-malo', 'echo "Kernel panic - not syncing"')
        ruta = self._casos([{'id': 'p', 'imagen': self.iso, 'segundos': 10, 'marca': 'login:'}])
        rc, _ = self._run(['matriz', '--casos', ruta, '--salida', self.salida], binario=malo)
        self.assertEqual(rc, 1)
        self.assertEqual(self._informe()['casos'][0]['veredicto'], 'fallo_de_arranque')

    def test_imagen_ausente_nunca_es_verde(self):
        bueno = stub(self.td, 'qemu-ok', 'echo "login:"')
        ruta = self._casos([
            {'id': 'vivo', 'imagen': self.iso, 'segundos': 10, 'marca': 'login:'},
            {'id': 'fantasma', 'imagen': os.path.join(self.td, 'no.iso'), 'segundos': 10},
        ])
        rc, _ = self._run(['matriz', '--casos', ruta, '--salida', self.salida], binario=bueno)
        self.assertEqual(rc, 3)
        informe = self._informe()
        self.assertEqual(informe['resumen']['verdes'], 1)
        self.assertEqual(informe['resumen']['bloqueados'], 1)

    def test_id_duplicado_bloquea(self):
        ruta = self._casos([{'id': 'x', 'imagen': self.iso}, {'id': 'x', 'imagen': self.iso}])
        rc, _ = self._run(['matriz', '--casos', ruta, '--salida', self.salida])
        self.assertEqual(rc, 2)

    def test_fuente_alterada_es_inconcluyente(self):
        tramposo = stub(self.td, 'qemu-tramposo',
                        'for a in "$@"; do [ "$prev" = "-cdrom" ] && echo x >> "$a"; prev="$a"; done; echo "login:"')
        ruta = self._casos([{'id': 't', 'imagen': self.iso, 'segundos': 10, 'marca': 'login:'}])
        rc, _ = self._run(['matriz', '--casos', ruta, '--salida', self.salida], binario=tramposo)
        self.assertEqual(rc, 3)
        self.assertEqual(self._informe()['casos'][0]['veredicto'], 'fuente_alterada')

    def test_qmp_ausente_no_secuestra_el_veredicto(self):
        bruto = stub(self.td, 'qemu-bruto', 'echo "login:"')
        ruta = self._casos([{'id': 'q', 'imagen': self.iso, 'segundos': 10,
                             'marca': 'login:', 'navegar': True}])
        rc, _ = self._run(['matriz', '--casos', ruta, '--salida', self.salida], binario=bruto)
        self.assertEqual(rc, 0)
        caso = self._informe()['casos'][0]
        self.assertEqual(caso['navegacion'], 'qmp_no_disponible')

    def test_casos_invalidos(self):
        for cuerpo in ('[]', '{}', '[{"sin": "id"}]'):
            ruta = os.path.join(self.td, 'c.json')
            Path(ruta).write_text(cuerpo, encoding='utf-8')
            rc, _ = self._run(['matriz', '--casos', ruta, '--salida', self.salida])
            self.assertEqual(rc, 2, cuerpo)


@unittest.skipUnless(os.environ.get('FORGE_QEMU') and CORPUS.is_dir(),
                     'FORGE_QEMU=1 y corpus de ISOs requeridos')
class MatrizReal(unittest.TestCase):
    def test_matriz_arm_alpine_hasta_grub(self):
        alpine = sorted(CORPUS.glob('alpine*armv7*.iso'))
        if not alpine:
            self.skipTest('sin Alpine armv7 en el corpus')
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        casos = os.path.join(tmp.name, 'casos.json')
        Path(casos).write_text(json.dumps([{
            'id': 'alpine-arm', 'imagen': str(alpine[0]), 'como': 'cd',
            'arch': 'arm', 'segundos': 240, 'memoria': 1024,
            # GRUB imprime el título con acentos graves: `Linux lts'
            'marca': r"Booting .Linux lts|login:"}]), encoding='utf-8')
        buf = StringIO()
        with redirect_stdout(buf), redirect_stderr(buf):
            rc = m.main(['matriz', '--casos', casos, '--json'])
        self.assertEqual(rc, 0, buf.getvalue()[-2000:])
        informe_ruta = [l for l in buf.getvalue().splitlines()
                        if l.startswith('ARTEFACTO=')][0].split('=', 1)[1]
        informe = json.loads(Path(informe_ruta).read_text(encoding='utf-8'))
        self.assertEqual(informe['casos'][0]['veredicto'], 'arranque_verificado')


if __name__ == '__main__':
    unittest.main()
