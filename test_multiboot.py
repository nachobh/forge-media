import gzip
import hashlib
import lzma
import os
import tempfile
import unittest
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest import mock

import extras_multiboot as mb
from extras_seguridad import Bloqueo

CORPUS = Path('/media/ignacia/home/deck/Downloads/isos')


def iso_sintetica():
    """ISO9660 mínima: descriptor de volumen con CD001 en el sector 16."""
    datos = bytearray(34816)
    datos[32768] = 1
    datos[32769:32774] = b'CD001'
    return bytes(datos)


def mbr_sintetico():
    datos = bytearray(1024)
    datos[510:512] = b'\x55\xaa'
    return bytes(datos)


class Magicos(unittest.TestCase):
    def test_reconoce_por_contenido(self):
        with tempfile.TemporaryDirectory() as td:
            for nombre, datos, esperado in (
                    ('a.iso', iso_sintetica(), 'iso9660'),
                    ('b.img', mbr_sintetico(), 'mbr'),
                    ('c.gz', gzip.compress(iso_sintetica()), 'gzip'),
                    ('d.xz', lzma.compress(iso_sintetica()), 'xz')):
                ruta = os.path.join(td, nombre)
                with open(ruta, 'wb') as f:
                    f.write(datos)
                fd = os.open(ruta, os.O_RDONLY)
                try:
                    self.assertIn(esperado, mb.magicos(fd), nombre)
                finally:
                    os.close(fd)


class Expandir(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.td = self.tmp.name
        self.iso = iso_sintetica()
        self.out = StringIO()

    def _run(self, *argv):
        buf = StringIO()
        with redirect_stdout(buf), redirect_stderr(buf):
            rc = mb.main(list(argv))
        self.out.getvalue()
        return rc, buf.getvalue()

    def _origen(self, nombre, datos):
        ruta = os.path.join(self.td, nombre)
        with open(ruta, 'wb') as f:
            f.write(datos)
        return ruta

    def test_gzip(self):
        origen = self._origen('a.iso.gz', gzip.compress(self.iso))
        salida = os.path.join(self.td, 'a.iso')
        rc, texto = self._run('expandir', '--origen', origen, '--salida', salida)
        self.assertEqual(rc, 0)
        self.assertIn('ARTEFACTO=' + salida, texto)
        self.assertEqual(Path(salida).read_bytes(), self.iso)
        self.assertIn(hashlib.sha256(self.iso).hexdigest(), texto)

    def test_xz(self):
        origen = self._origen('b.img.xz', lzma.compress(mbr_sintetico()))
        salida = os.path.join(self.td, 'b.img')
        rc, _ = self._run('expandir', '--origen', origen, '--salida', salida)
        self.assertEqual(rc, 0)
        self.assertEqual(Path(salida).read_bytes(), mbr_sintetico())

    def test_zip_miembro_unico_bootable(self):
        with tempfile.NamedTemporaryFile(dir=self.td, suffix='.zip', delete=False) as z:
            with zipfile.ZipFile(z, 'w') as zf:
                zf.writestr('README.txt', 'hola')
                zf.writestr('disk.img', mbr_sintetico())
        rc, texto = self._run('expandir', '--origen', z.name,
                              '--salida', os.path.join(self.td, 'disk.img'))
        self.assertEqual(rc, 0)
        self.assertIn('disk.img', texto)

    def test_zip_ambiguo_bloqueado(self):
        with tempfile.NamedTemporaryFile(dir=self.td, suffix='.zip', delete=False) as z:
            with zipfile.ZipFile(z, 'w') as zf:
                zf.writestr('a.iso', self.iso)
                zf.writestr('b.iso', self.iso)
        rc, _ = self._run('expandir', '--origen', z.name,
                          '--salida', os.path.join(self.td, 'x.iso'))
        self.assertEqual(rc, 2)

    def test_zip_miembro_forzado(self):
        with tempfile.NamedTemporaryFile(dir=self.td, suffix='.zip', delete=False) as z:
            with zipfile.ZipFile(z, 'w') as zf:
                zf.writestr('a.iso', self.iso)
                zf.writestr('b.iso', mbr_sintetico())
        salida = os.path.join(self.td, 'b.iso')
        rc, _ = self._run('expandir', '--origen', z.name, '--miembro', 'b.iso',
                          '--salida', salida)
        self.assertEqual(rc, 0)
        self.assertEqual(Path(salida).read_bytes(), mbr_sintetico())

    def test_lz4(self):
        import shutil
        import subprocess
        if not shutil.which('lz4'):
            self.skipTest('lz4 no instalado')
        crudo = os.path.join(self.td, 'raw.img')
        datos = mbr_sintetico() * 100
        Path(crudo).write_bytes(datos)
        subprocess.run(['lz4', '-q', crudo, crudo + '.lz4'], check=True)
        salida = os.path.join(self.td, 'raw.img.bin')
        rc, _ = self._run('expandir', '--origen', crudo + '.lz4', '--salida', salida)
        self.assertEqual(rc, 0)
        self.assertEqual(Path(salida).read_bytes(), datos)

    def test_no_comprimido(self):
        origen = self._origen('plano.iso', self.iso)
        rc, _ = self._run('expandir', '--origen', origen,
                          '--salida', os.path.join(self.td, 'out.iso'))
        self.assertEqual(rc, 2)

    def test_salida_existente_rechazada(self):
        origen = self._origen('a.iso.gz', gzip.compress(self.iso))
        salida = self._origen('a.iso', b'viejo')
        rc, _ = self._run('expandir', '--origen', origen, '--salida', salida)
        self.assertEqual(rc, 2)
        self.assertEqual(Path(salida).read_bytes(), b'viejo')

    def test_dry_run_no_escribe(self):
        origen = self._origen('a.iso.gz', gzip.compress(self.iso))
        salida = os.path.join(self.td, 'a.iso')
        rc, texto = self._run('expandir', '--origen', origen, '--salida', salida,
                              '--dry-run')
        self.assertEqual(rc, 0)
        self.assertIn('Plan: ', texto)
        self.assertFalse(os.path.exists(salida))

    def test_contenido_desconocido_rc1(self):
        origen = self._origen('datos.gz', gzip.compress(b'solo texto ' * 100))
        salida = os.path.join(self.td, 'datos.bin')
        rc, texto = self._run('expandir', '--origen', origen, '--salida', salida)
        self.assertEqual(rc, 1)
        self.assertIn('ARTEFACTO=' + salida, texto)
        self.assertTrue(os.path.isfile(salida))


class Entradas(unittest.TestCase):
    def test_id_derivada(self):
        self.assertEqual(mb.id_de('/x/dsl-2024.rc7.iso', None), 'dsl-2024-rc7')
        self.assertEqual(mb.id_de('/x/Hirens.BootCD.10.2.zip', None), 'hirens-bootcd-10-2')
        with self.assertRaises(Bloqueo):
            mb.id_de('/x/λ.iso', None)
        with self.assertRaises(Bloqueo):
            mb.id_de('/x/a.iso', 'MAL id!')

    def test_entrada_y_reemplazo_idempotente(self):
        bloque = mb.entrada('dcore', 'dCore "64"', '/boot/bzImage64', '/boot/rootfs.gz', '')
        self.assertIn('loopback loop $isofile', bloque)
        self.assertIn('iso-scan/filename=$isofile', bloque)
        self.assertIn('initrd (loop)/boot/rootfs.gz', bloque)
        self.assertNotIn('""', bloque)
        cfg = 'menuentry "otro" {\n}\n'
        una = mb.colocar_entrada(cfg, bloque, 'dcore')
        dos = mb.colocar_entrada(una, bloque, 'dcore')
        self.assertEqual(una.count('# forge-media:id=dcore'), 1)
        self.assertEqual(una, dos)
        self.assertIn('menuentry "otro"', dos)
        self.assertIn('\tlinux (loop)/boot/bzImage64 iso-scan/filename=$isofile', dos)

    def test_marca_corrupta(self):
        cfg = 'x\n# forge-media:id=a\nsin cierre\n'
        with self.assertRaises(Bloqueo):
            mb.colocar_entrada(cfg, 'bloque', 'a')


@unittest.skipUnless(CORPUS.is_dir(), 'corpus ISO no disponible')
class Corpus(unittest.TestCase):
    """Solo lectura sobre el corpus real del usuario."""

    def _tipos(self, ruta):
        fd = os.open(str(ruta), os.O_RDONLY)
        try:
            return mb.magicos(fd)
        finally:
            os.close(fd)

    def test_gz_real_detecta_kernel(self):
        gz = CORPUS / 'piCore-17.0.img.gz'
        if not gz.is_file():
            self.skipTest('sin piCore')
        with tempfile.TemporaryDirectory() as td:
            salida = os.path.join(td, 'piCore.img')
            buf = StringIO()
            with redirect_stdout(buf), redirect_stderr(buf):
                rc = mb.main(['expandir', '--origen', str(gz), '--salida', salida])
            self.assertEqual(rc, 0)
            self.assertIn('mbr', self._tipos(Path(salida)))

    def test_kernel_en_isos_reales(self):
        encontrados = {}
        for nombre in ('dCore-stretch64.iso', 'dsl-4.11.rc2.iso'):
            ruta = CORPUS / nombre
            if not ruta.is_file():
                continue
            fd = os.open(str(ruta), os.O_RDONLY)
            try:
                linux, initrd, _ = mb.detectar_kernel(fd, os.fstat(fd).st_size)
            finally:
                os.close(fd)
            encontrados[nombre] = (linux, initrd)
        if not encontrados:
            self.skipTest('sin ISOs de prueba')
        for nombre, (linux, _) in encontrados.items():
            self.assertIsNotNone(linux, nombre)


if __name__ == '__main__':
    unittest.main()
