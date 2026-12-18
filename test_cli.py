#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tests de la CLI de forge-media."""
import json
import os
import re
import subprocess
import sys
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
    env.pop("FORGE_I18N_DIR", None)
    env.update(extra)
    return env


def run(args, env, input="", timeout=60):
    return subprocess.run(["bash", FORJA, *args], input=input,
                          capture_output=True, text=True, env=env,
                          timeout=timeout, check=False)


class CliTests(unittest.TestCase):
    def test_version_semver(self):
        with tempfile.TemporaryDirectory() as td:
            r = run(["--version"], env_base(td))
            self.assertEqual(r.returncode, 0)
            self.assertRegex(r.stdout.strip(),
                             r"^forge-media \d+\.\d+\.\d+$")

    def test_help(self):
        with tempfile.TemporaryDirectory() as td:
            r = run(["--help"], env_base(td))
            self.assertEqual(r.returncode, 0)
            self.assertIn("herramientas", r.stdout)

    def test_lang_invalido_rc2(self):
        with tempfile.TemporaryDirectory() as td:
            r = run(["--lang", "fr", "--version"], env_base(td))
            # --version sale antes del idioma; con menú sí bloquea
            r2 = run(["--lang", "fr"], env_base(td), input="0\n")
            self.assertEqual(r2.returncode, 2)
            self.assertIn("idioma desconocido", r2.stderr)

    def test_modo_herramientas_ok(self):
        with tempfile.TemporaryDirectory() as td:
            r = run(["--tipo", "herramientas"], env_base(td))
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("disponibles", r.stdout + r.stderr)

    def test_modo_herramientas_json(self):
        with tempfile.TemporaryDirectory() as td:
            r = run(["--tipo", "herramientas", "--json"], env_base(td))
            self.assertEqual(r.returncode, 0, r.stderr)
            datos = json.loads(r.stdout)
            self.assertGreaterEqual(datos["disponibles"], 5)
            self.assertIn("herramientas", datos)

    def test_modo_pendiente_rc2(self):
        with tempfile.TemporaryDirectory() as td:
            r = run(["--tipo", "grabar"], env_base(td))
            self.assertEqual(r.returncode, 2)
            self.assertIn("pendiente", r.stderr)

    def test_modo_desconocido_rc2(self):
        with tempfile.TemporaryDirectory() as td:
            r = run(["--tipo", "cosa-imposible"], env_base(td))
            self.assertEqual(r.returncode, 2)

    def test_dry_run_plan(self):
        with tempfile.TemporaryDirectory() as td:
            r = run(["--dry-run", "--tipo", "herramientas"], env_base(td))
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("Plan:", r.stdout)

    def test_ui_grafica_degrada_a_texto(self):
        with tempfile.TemporaryDirectory() as td:
            r = run(["--ui", "zenity", "--dry-run", "--tipo",
                     "herramientas"], env_base(td))
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("sigo en texto", r.stderr)
            self.assertIn("Plan:", r.stdout)


if __name__ == "__main__":
    unittest.main()
