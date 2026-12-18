#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tests del i18n de forge-media: paridad, respaldo duro y selector por flags."""
import ast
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
sys.path.insert(0, str(AQUI))
import i18n  # noqa: E402


def env_base(td, **extra):
    env = dict(os.environ,
               XDG_CONFIG_HOME=str(Path(td) / "config"),
               XDG_STATE_HOME=str(Path(td) / "state"))
    env.pop("FORGE_LANG", None)
    env.pop("FORGE_I18N_DIR", None)
    env.update(extra)
    return env


class Catalogos(unittest.TestCase):
    def test_comprobar(self):
        r = subprocess.run([sys.executable, str(AQUI / "i18n.py"),
                            "--comprobar"], capture_output=True, text=True,
                           check=False)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_paridad(self):
        es = json.loads((AQUI / "i18n" / "es.json").read_text(encoding="utf-8"))
        en = json.loads((AQUI / "i18n" / "en.json").read_text(encoding="utf-8"))
        self.assertEqual(set(es), set(en))
        for k, v in es.items():
            self.assertRegex(k, r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$")
            self.assertTrue(v.strip())
            self.assertEqual(
                sorted(re.findall(r"(?<!\{)\{([a-z][a-z0-9_]*)\}(?!\})", v)),
                sorted(re.findall(r"(?<!\{)\{([a-z][a-z0-9_]*)\}(?!\})",
                                  en[k])), k)

    def test_literales_bash_coinciden(self):
        es = json.loads((AQUI / "i18n" / "es.json").read_text(encoding="utf-8"))
        texto = (AQUI / "forge_media.sh").read_text(encoding="utf-8")
        texto = '\n'.join(line for line in texto.splitlines() if not line.lstrip().startswith('#'))
        for m in re.finditer(r"\b(?:t\s+\w+|tr_)\s+([a-z][a-z0-9_.]*)\s+'([^']*)'", texto):
            self.assertIn(m.group(1), es)
            self.assertEqual(m.group(2), es[m.group(1)], m.group(1))

    def test_literales_python_coinciden(self):
        es = json.loads((AQUI / 'i18n' / 'es.json').read_text(encoding='utf-8'))
        for path in AQUI.glob('extras_*.py'):
            tree = ast.parse(path.read_text(encoding='utf-8'))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 't':
                    self.assertGreaterEqual(len(node.args), 2, str(path))
                    key, literal = (ast.literal_eval(a) for a in node.args[:2])
                    self.assertIn(key, es, '%s:%s' % (path, node.lineno))
                    self.assertEqual(literal, es[key], '%s:%s' % (path, node.lineno))


class Respaldo(unittest.TestCase):
    def setUp(self):
        i18n._CACHE.clear()
        i18n._AVISO.clear()

    def tearDown(self):
        i18n._CACHE.clear()
        os.environ.pop("FORGE_LANG", None)
        os.environ.pop("FORGE_I18N_DIR", None)

    def test_sin_catalogo_literal(self):
        with tempfile.TemporaryDirectory() as td:
            os.environ["FORGE_I18N_DIR"] = td
            os.environ["FORGE_LANG"] = "en"
            self.assertEqual(i18n.t("menu.title", "Forja SD"), "Forja SD")

    def test_bash_catalogo_roto_sigue_es(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td) / "i18n"
            d.mkdir()
            (d / "es.json").write_text("{ roto", encoding="utf-8")
            env = env_base(td, FORGE_I18N_DIR=str(d))
            r = subprocess.run(["bash", FORJA], input="0\n",
                               capture_output=True, text=True, env=env,
                               timeout=60, check=False)
            self.assertIn("=== Forge Media", r.stdout + r.stderr)


class Idioma(unittest.TestCase):
    def test_default_es(self):
        with tempfile.TemporaryDirectory() as td:
            r = subprocess.run(["bash", FORJA], input="0\n",
                               capture_output=True, text=True,
                               env=env_base(td), timeout=60, check=False)
            self.assertIn("Salir", r.stdout)

    def test_lang_en(self):
        with tempfile.TemporaryDirectory() as td:
            r = subprocess.run(["bash", FORJA, "--lang", "en"], input="0\n",
                               capture_output=True, text=True,
                               env=env_base(td), timeout=60, check=False)
            self.assertIn("Exit", r.stdout)
            self.assertNotIn("Salir", r.stdout)

    def test_entorno_forja_lang(self):
        with tempfile.TemporaryDirectory() as td:
            r = subprocess.run(["bash", FORJA], input="0\n",
                               capture_output=True, text=True,
                               env=env_base(td, FORGE_LANG="en"),
                               timeout=60, check=False)
            self.assertIn("Diagnostics", r.stdout)

    def test_precedencia_flag_sobre_entorno(self):
        with tempfile.TemporaryDirectory() as td:
            r = subprocess.run(["bash", FORJA, "--lang", "es"], input="0\n",
                               capture_output=True, text=True,
                               env=env_base(td, FORGE_LANG="en"),
                               timeout=60, check=False)
            self.assertIn("Salir", r.stdout)


if __name__ == "__main__":
    unittest.main()
