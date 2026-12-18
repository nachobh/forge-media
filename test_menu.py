#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tests del menú guiado de forge-media (navegación por stdin pipeado)."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

AQUI = Path(__file__).resolve().parent
FORJA = str(AQUI / "forge_media.sh")


def env_base(td, **extra):
    env = dict(os.environ,
               XDG_CONFIG_HOME=str(Path(td) / "config"),
               XDG_STATE_HOME=str(Path(td) / "state"))
    env.pop("FORGE_LANG", None)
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
            self.assertIn("=== Forge Media", r.stdout)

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

    def test_hojas_m1_plan_y_cancelacion(self):
        with tempfile.TemporaryDirectory() as td:
            image = Path(td) / 'own.img'
            with image.open('wb') as f:
                f.truncate(64 * 1024 * 1024)
            before = image.stat().st_mtime_ns
            for group, leaf, mode in ((1, 2, 'analizar'), (1, 3, 'superficie'),
                                      (1, 4, 'checksum'), (2, 1, 'clonar'), (2, 2, 'fat32')):
                keys = '%d\n%d\n1\n%s\n' % (group, leaf, image)
                if group == 2:
                    keys += str(Path(td) / 'output') + '\n'
                if mode == 'clonar':
                    keys += str(Path(td) / 'rescue.map') + '\n'
                keys += '0\n0\n'
                r = run_menu(keys, env_base(td), args=('--dry-run',))
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn('CLI: ./forge_media.sh --tipo ' + mode, r.stdout)
                self.assertIn('Plan: ', r.stdout)
            self.assertEqual(image.stat().st_mtime_ns, before)
            self.assertFalse((Path(td) / 'output').exists())
            self.assertFalse((Path(td) / 'rescue.map').exists())
            for keys in ('1\n2\n', '2\n1\n1\n', '1\n3\n0\n0\n0\n'):
                r = run_menu(keys, env_base(td))
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertNotIn('Plan: ', r.stdout)

    def test_hoja_plan_por_defecto(self):
        with tempfile.TemporaryDirectory() as td:
            image = Path(td) / 'own.img'
            image.write_bytes(b'\0' * 512)
            r = run_menu('1\n4\n1\n%s\n0\n0\n0\n' % image, env_base(td))
            self.assertIn('Plan: ', r.stdout)
            self.assertIn('por defecto solo plan', r.stderr)

    def test_opcion_diag_desconocida(self):
        with tempfile.TemporaryDirectory() as td:
            r = run_menu("1\n8\n0\n0\n", env_base(td))
            self.assertIn("opción desconocida: 8", r.stderr)


if __name__ == "__main__":
    unittest.main()
