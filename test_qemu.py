import os
import stat
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest import mock

import extras_qemu as q
from test_multiboot import iso_sintetica, mbr_sintetico

CORPUS = Path('/media/ignacia/home/deck/Downloads/isos')


def stub(td, nombre, cuerpo):
    ruta = os.path.join(td, nombre)
    Path(ruta).write_text('#!/bin/sh\n' + cuerpo, encoding='utf-8')
    os.chmod(ruta, os.stat(ruta).st_mode | stat.S_IEXEC | stat.S_IXGRP)
    return ruta


class Qemu(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.td = self.tmp.name
        self.iso = os.path.join(self.td, 'a.iso')
        Path(self.iso).write_bytes(iso_sintetica())
        self.img = os.path.join(self.td, 'a.img')
        Path(self.img).write_bytes(mbr_sintetico())

    def _run(self, argv, binario=None):
        buf = StringIO()
        with mock.patch.object(q.common, 'disponible',
                               lambda n: binario if n == 'qemu-system-x86_64' else None):
            with redirect_stdout(buf), redirect_stderr(buf):
                rc = q.main(list(argv))
        return rc, buf.getvalue()

    def test_dry_run_sin_qemu(self):
        rc, texto = self._run(['qemu', '--imagen', self.iso, '--dry-run'])
        self.assertEqual(rc, 0)
        self.assertIn('Plan: ', texto)
        self.assertIn('-cdrom', texto)

    def test_marca_encuentra_arranque(self):
        binario = stub(self.td, 'qemu', 'echo "Booting Linux"; exit 0')
        rc, texto = self._run(['qemu', '--imagen', self.iso, '--segundos', '10'],
                              binario=binario)
        self.assertEqual(rc, 0)
        self.assertIn('arranque_verificado', texto)
        self.assertIn('ARTEFACTO=', texto)

    def test_panic_es_negativo(self):
        binario = stub(self.td, 'qemu', 'echo "Kernel panic - not syncing"')
        rc, texto = self._run(['qemu', '--imagen', self.iso, '--segundos', '10'],
                              binario=binario)
        self.assertEqual(rc, 1)
        self.assertIn('fallo_de_arranque', texto)

    def test_termina_sin_evidencia(self):
        binario = stub(self.td, 'qemu', 'true')
        rc, texto = self._run(['qemu', '--imagen', self.iso, '--segundos', '10'],
                              binario=binario)
        self.assertEqual(rc, 1)
        self.assertIn('qemu_termino_sin_evidencia', texto)

    def test_plazo_sin_evidencia(self):
        binario = stub(self.td, 'qemu', 'sleep 30')
        rc, texto = self._run(['qemu', '--imagen', self.img, '--como', 'disco',
                               '--segundos', '10'], binario=binario)
        self.assertEqual(rc, 3)
        self.assertIn('sin_evidencia_en_plazo', texto)

    def test_papeles_y_magicos(self):
        rc, _ = self._run(['qemu', '--imagen', self.iso, '--como', 'disco'])
        self.assertEqual(rc, 2)   # iso no vale como disco
        rc, _ = self._run(['qemu', '--imagen', self.img, '--como', 'cd'])
        self.assertEqual(rc, 2)   # mbr no vale como cd
        plano = os.path.join(self.td, 'plano.bin')
        Path(plano).write_bytes(b'x' * 4096)
        rc, _ = self._run(['qemu', '--imagen', plano])
        self.assertEqual(rc, 2)   # auto no reconoce nada

    def test_rangos_y_falta_qemu(self):
        rc, _ = self._run(['qemu', '--imagen', self.iso, '--segundos', '5'])
        self.assertEqual(rc, 2)
        rc, texto = self._run(['qemu', '--imagen', self.iso, '--segundos', '10'])
        self.assertEqual(rc, 2)   # sin binario y sin dry-run
        self.assertIn('falta_qemu_system_x86_64', texto)
        rc, texto = self._run(['qemu', '--imagen',
                               os.path.join(self.td, 'no-existe.iso')])
        self.assertEqual(rc, 2)   # ausencia es uso, no evidencia incompleta
        self.assertIn('imagen_no_existe', texto)

    def test_arm_dry_run(self):
        code = os.path.join(self.td, 'CODE.fd')
        Path(code).write_bytes(b'\x00' * 64)
        Path(self.td, 'VARS.fd').write_bytes(b'\x00' * 64)
        with mock.patch.object(q, 'OVMF_CANDIDATOS', {'arm': (code,)}):
            rc, texto = self._run(['qemu', '--imagen', self.iso, '--como', 'cd',
                                   '--arch', 'arm', '--dry-run'])
        self.assertEqual(rc, 0)
        self.assertIn('-machine virt', texto)
        self.assertIn('scsi-cd,drive=cd0', texto)
        self.assertIn('if=pflash,format=raw,readonly=on', texto)
        self.assertNotIn('format=ro,', texto)

    def test_arm_disco_snapshot(self):
        code = os.path.join(self.td, 'CODE.fd')
        Path(code).write_bytes(b'\x00' * 64)
        Path(self.td, 'VARS.fd').write_bytes(b'\x00' * 64)
        with mock.patch.object(q, 'OVMF_CANDIDATOS', {'arm': (code,)}):
            rc, texto = self._run(['qemu', '--imagen', self.img, '--como', 'disco',
                                   '--arch', 'arm', '--dry-run'])
        self.assertEqual(rc, 0)
        self.assertIn('scsi-hd,drive=d0', texto)
        self.assertIn('snapshot=on', texto)

    def test_kernel_en_arm_bloqueado(self):
        rc, texto = self._run(['qemu', '--imagen', self.iso, '--como', 'kernel',
                               '--arch', 'arm', '--dry-run'])
        self.assertEqual(rc, 2)
        self.assertIn('kernel_requiere_x86', texto)

    def test_snapshot_en_disco(self):
        rc, texto = self._run(['qemu', '--imagen', self.img, '--como', 'disco',
                               '--dry-run'])
        self.assertEqual(rc, 0)
        self.assertIn('snapshot=on', texto)


@unittest.skipUnless(os.environ.get('FORGE_QEMU') == '1' and
                     (CORPUS / 'dCore-stretch64.iso').is_file(),
                     'FORGE_QEMU=1 y corpus requeridos')
class QemuReal(unittest.TestCase):
    def test_arranque_dcore_como_kernel(self):
        # -cdrom no prueba el SO: sin console=ttyS0 en la cmdline de la ISO el
        # serial queda mudo. El modo kernel extrae vmlinuz+initrd (el initrd lo
        # dicta isolinux.cfg) y arranca con consola serial: evidencia real.
        buf = StringIO()
        with redirect_stdout(buf), redirect_stderr(buf):
            rc = q.main(['qemu', '--imagen', str(CORPUS / 'dCore-stretch64.iso'),
                         '--como', 'kernel', '--segundos', '240',
                         '--marca', r'login|root@|\$ '])
        self.assertEqual(rc, 0, buf.getvalue()[-2000:])

    def test_arranque_alpine_arm(self):
        iso = next((p for p in CORPUS.glob('alpine*armv7*.iso') if p.is_file()), None)
        if iso is None:
            self.skipTest('sin ISO armv7')
        buf = StringIO()
        with redirect_stdout(buf), redirect_stderr(buf):
            rc = q.main(['qemu', '--imagen', str(iso), '--como', 'cd',
                         '--arch', 'arm', '--segundos', '240',
                         '--marca', r'Booting|login|GNU GRUB'])
        self.assertEqual(rc, 0, buf.getvalue()[-2000:])

    def test_dry_run_como_kernel(self):
        buf = StringIO()
        with mock.patch.object(q.common, 'disponible', lambda n: None):
            with redirect_stdout(buf), redirect_stderr(buf):
                rc = q.main(['qemu', '--imagen', str(CORPUS / 'dCore-stretch64.iso'),
                             '--como', 'kernel', '--dry-run'])
        self.assertEqual(rc, 0)
        self.assertIn('-kernel', buf.getvalue())


if __name__ == '__main__':
    unittest.main()
