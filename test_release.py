import json
import os
import re
import subprocess
import unittest
from pathlib import Path

RAIZ = Path(os.path.dirname(os.path.abspath(__file__)))


class Release(unittest.TestCase):
    def test_version_alinea_con_changelog(self):
        bash = (RAIZ / 'forge_media.sh').read_text(encoding='utf-8')
        version = re.search(r'^VERSION="([^"]+)"', bash, re.MULTILINE).group(1)
        changelog = (RAIZ / 'CHANGELOG.md').read_text(encoding='utf-8')
        publicada = re.search(r'^## \[(\d+\.\d+\.\d+)\]', changelog, re.MULTILINE).group(1)
        self.assertEqual(version, publicada)

    def test_licencia_y_lecturas_presentes(self):
        for nombre in ('LICENSE', 'README.md', 'README_es.md', 'CHANGELOG.md'):
            self.assertTrue((RAIZ / nombre).is_file(), nombre)

    def test_catalogos_en_paridad(self):
        resultado = subprocess.run(['python3', str(RAIZ / 'i18n.py'), '--comprobar'],
                                   cwd=RAIZ, capture_output=True, text=True)
        self.assertEqual(resultado.returncode, 0, resultado.stdout + resultado.stderr)

    def test_todo_el_codigo_se_importa(self):
        import importlib
        for modulo in sorted(p.stem for p in RAIZ.glob('extras_*.py')):
            importlib.import_module(modulo)

    def test_sin_publicar_vacio(self):
        changelog = (RAIZ / 'CHANGELOG.md').read_text(encoding='utf-8')
        tramo = re.search(r'## \[Sin publicar\]\n(.*?)\n## \[', changelog, re.DOTALL)
        self.assertEqual((tramo.group(1) if tramo else '').strip(), '')


if __name__ == '__main__':
    unittest.main()
