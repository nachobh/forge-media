#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tests del menú guiado de forja-sd (navegación por stdin pipeado)."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

AQUI = Path(__file__).resolve().parent
FORJA = str(AQUI / "forja_sd.sh")


def env_base(td, **extra):
    env = dict(os.environ,
               XDG_CONFIG_HOME=str(Path(td) / "config"),
               XDG_STATE_HOME=str(Path(td) / "state"))
    env.pop("FORJA_LANG", None)
    env.update(extra)
    return env


def run_menu(teclas, env, args=()):
    return subprocess.run(["bash", FORJA, *args], input=teclas,
                          capture_output=True, text=True, env=env,
                          timeout=60, check=False)


class MenuTests(unittest.TestCase):
    def test_salir(self):
        with tempfile.TemporaryDirectory() as td:
            r = run_menu("0\n", env_base(td))
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("=== Forja SD", r.stdout)

    def test_eof_sale_limpio(self):
        with tempfile.TemporaryDirectory() as td:
            r = run_menu("", env_base(td))
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_grupo_desconocido(self):
        with tempfile.TemporaryDirectory() as td:
            r = run_menu("9\n0\n", env_base(td))
            self.assertIn("grupo desconocido: 9", r.stderr)

    def test_apartado_pendiente(self):
        with tempfile.TemporaryDirectory() as td:
            r = run_menu("7\n0\n", env_base(td))
            self.assertIn("hito siguiente", r.stderr)

    def test_diag_herramientas_y_volver(self):
        with tempfile.TemporaryDirectory() as td:
            r = run_menu("1\n1\n0\n0\n", env_base(td))
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("disponibles", r.stdout)

    def test_diag_dry_run(self):
        with tempfile.TemporaryDirectory() as td:
            r = run_menu("1\n1\n0\n0\n", env_base(td),
                         args=("--dry-run",))
            self.assertIn("Plan:", r.stdout)

    def test_opcion_diag_desconocida(self):
        with tempfile.TemporaryDirectory() as td:
            r = run_menu("1\n8\n0\n0\n", env_base(td))
            self.assertIn("opción desconocida: 8", r.stderr)


if __name__ == "__main__":
    unittest.main()
