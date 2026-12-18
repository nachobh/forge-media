#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tests de la barrera de seguridad (válida también como root)."""
import os
import stat
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock
import extras_comun as common
from pathlib import Path

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI))
from extras_seguridad import (Bloqueo, confirmar_frase,  # noqa: E402
                              dispositivo_ocupado, resolver_destino)


class Destino(unittest.TestCase):
    def test_sin_destino_bloquea(self):
        with self.assertRaises(Bloqueo):
            resolver_destino()

    def test_ambos_bloquea(self):
        with self.assertRaises(Bloqueo):
            resolver_destino(imagen="x", dispositivo="/dev/sdz")

    def test_imagen_regular_ok(self):
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "disco.img"
            f.write_bytes(b"\0" * 512)
            tipo, ruta = resolver_destino(imagen=str(f))
            self.assertEqual(tipo, "imagen")
            self.assertEqual(Path(ruta).name, "disco.img")

    def test_imagen_enlace_rechazada(self):
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "real.img"
            f.write_bytes(b"\0")
            enlace = Path(td) / "atajo.img"
            enlace.symlink_to(f)
            with self.assertRaises(Bloqueo):
                resolver_destino(imagen=str(enlace))

    def test_imagen_no_regular_rechazada(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(Bloqueo):
                resolver_destino(imagen=td)  # un directorio

    def test_dispositivo_debe_ser_bloque(self):
        with mock.patch('extras_seguridad.os.path.islink', return_value=False), mock.patch('extras_seguridad.os.stat', return_value=SimpleNamespace(st_mode=stat.S_IFCHR)):
            with self.assertRaises(Bloqueo):
                resolver_destino(dispositivo='/dev/forja-fixture')
        with mock.patch('extras_seguridad.os.path.islink', return_value=False), mock.patch('extras_seguridad.os.stat', side_effect=FileNotFoundError):
            with self.assertRaises(Bloqueo):
                resolver_destino(dispositivo='/dev/forja-missing')
        with self.assertRaises(Bloqueo):
            resolver_destino(dispositivo='forja-fixture')

    def test_dispositivo_bloque_ok(self):
        with mock.patch('extras_seguridad.os.path.islink', return_value=False), mock.patch('extras_seguridad.os.stat', return_value=SimpleNamespace(st_mode=stat.S_IFBLK)):
            tipo, ruta = resolver_destino(dispositivo='/dev/forja-fixture')
        self.assertEqual(tipo, 'dispositivo')


class Frase(unittest.TestCase):
    def test_frase_exacta(self):
        self.assertTrue(confirmar_frase("GRABAR", "sdb", 7948206080,
                                        "GRABAR sdb 7948206080"))

    def test_frase_aproximada_no_vale(self):
        self.assertFalse(confirmar_frase("GRABAR", "sdb", 7948206080, "si"))
        self.assertFalse(confirmar_frase("GRABAR", "sdb", 7948206080,
                                         "GRABAR sdb 7948206081"))
        self.assertFalse(confirmar_frase("GRABAR", "sdb", 1, None))


class Ocupacion(unittest.TestCase):
    MOUNTINFO = (
        "36 1 8:2 / / rw,relatime - ext4 /dev/sda2 rw\n"
        "37 1 8:1 /boot/efi rw - vfat /dev/sda1 rw\n")

    def test_ruta_montada_ocupada(self):
        # /dev/sda2 aparece como fuente de la raíz
        with mock.patch('extras_seguridad.os.stat', side_effect=FileNotFoundError):
            self.assertTrue(dispositivo_ocupado('/dev/sda2', self.MOUNTINFO))

    def test_no_montada_libre(self):
        with mock.patch('extras_seguridad.os.stat', side_effect=FileNotFoundError):
            self.assertFalse(dispositivo_ocupado('/dev/sdz9', self.MOUNTINFO))

    def test_major_minor_tercer_campo(self):
        st = SimpleNamespace(st_rdev=os.makedev(8, 2))
        with mock.patch('extras_seguridad.os.stat', return_value=st):
            self.assertTrue(dispositivo_ocupado('/dev/forja-alias', self.MOUNTINFO))


class SeguridadM1(unittest.TestCase):
    def test_bloque_exige_tty_y_frase_y_detecta_cambio(self):
        import io
        class TTY(io.StringIO):
            def isatty(self):
                return True
        st = SimpleNamespace(st_mode=stat.S_IFBLK, st_dev=7, st_ino=10,
                             st_rdev=os.makedev(7, 42), st_size=0, st_mtime_ns=1)
        args = SimpleNamespace(imagen=None, dispositivo='/dev/forja-fixture',
                               sector=512, modo='checksum', dry_run=False)
        with mock.patch.object(common, 'sin_enlaces'), mock.patch.object(common, 'resolver_destino', return_value=('dispositivo', args.dispositivo)), mock.patch.object(common.os, 'stat', return_value=st), mock.patch.object(common, 'bloque_meta', return_value=(67108864, 512)), mock.patch.object(common, 'huella_bloque', return_value=[67108864, 512, ['diskseq', '42']]), mock.patch.object(sys, 'stderr', TTY()):
            with mock.patch.object(sys, 'stdin', io.StringIO('CHECKSUM forja-fixture 67108864\n')):
                with self.assertRaisesRegex(Bloqueo, 'tty_required'):
                    common.destino(args)
            with mock.patch.object(sys, 'stdin', TTY('yes\n')):
                with self.assertRaisesRegex(Bloqueo, 'confirmation'):
                    common.destino(args)
            with mock.patch.object(sys, 'stdin', TTY('CHECKSUM forja-fixture 67108864\n')):
                self.assertEqual(common.destino(args)[1], 67108864)
            with mock.patch.object(common, 'huella_bloque', return_value=[67108864, 512, ['diskseq', '43']]), mock.patch.object(common.os, 'open', side_effect=AssertionError('must not open changed medium')):
                with self.assertRaisesRegex(Bloqueo, 'block_changed'):
                    with common.abrir(args):
                        pass

    def test_enlace_en_directorio_rechazado(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / 'real').mkdir()
            (root / 'real/image').write_bytes(b'data')
            (root / 'alias').symlink_to(root / 'real', target_is_directory=True)
            with self.assertRaisesRegex(Bloqueo, 'symlink'):
                common.sin_enlaces(str(root / 'alias/image'))


if __name__ == "__main__":
    unittest.main()
