#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tests de la barrera de seguridad (válida también como root)."""
import os
import stat
import sys
import tempfile
import unittest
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
        with self.assertRaises(Bloqueo):
            resolver_destino(dispositivo="/dev/null")  # carácter
        with self.assertRaises(Bloqueo):
            resolver_destino(dispositivo="/dev/no-existe-xyz")
        with self.assertRaises(Bloqueo):
            resolver_destino(dispositivo="sda")  # sin prefijo /dev/

    @unittest.skipUnless(os.path.exists("/dev/loop0"), "sin /dev/loop0")
    def test_dispositivo_bloque_ok(self):
        tipo, ruta = resolver_destino(dispositivo="/dev/loop0")
        self.assertEqual(tipo, "dispositivo")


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
        self.assertTrue(dispositivo_ocupado("/dev/sda2", self.MOUNTINFO))

    def test_no_montada_libre(self):
        self.assertFalse(dispositivo_ocupado("/dev/sdz9", self.MOUNTINFO))


if __name__ == "__main__":
    unittest.main()
