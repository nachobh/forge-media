"""M2 truncation is strictly a plan: exclusive ends, identity and GPT guards."""
import contextlib
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

import extras_capacidad as cap
import extras_comun as common
from extras_seguridad import Bloqueo


class Recorte(unittest.TestCase):
    def data(self, prefix=16 * cap.MIB, size=64 * cap.MIB):
        return dict(schema=1, mode='medir', scope='device', verdict='counterfeit',
                    verified_prefix_bytes=prefix, advertised_bytes=size, rc=1)

    def test_margin_rounding_exclusive_end_and_no_actions(self):
        for sector in (512, 4096):
            plan = cap.calcular_recorte(self.data(16 * cap.MIB + sector), 2, 'mbr', sector)
            self.assertEqual(plan['safe_end_bytes'], 14 * cap.MIB)
            self.assertLess(plan['partition_end_bytes'], 16 * cap.MIB)
            self.assertEqual(plan['writes'], [])
            self.assertTrue(plan['plan_only'])
        self.assertEqual(cap.calcular_recorte(self.data(), 0)['safe_end_bytes'], 16 * cap.MIB)

    def test_invalid_margin_or_evidence(self):
        for margin in (-1, 15, 16, 200, True, 0.1):
            with self.assertRaises(Bloqueo):
                cap.calcular_recorte(self.data(), margin)
        for fields in [dict(verdict='inconclusive'), dict(rc=3), dict(scope='free_space'),
                       dict(verified_prefix_bytes=0), dict(verified_prefix_bytes=65 * cap.MIB),
                       dict(verified_prefix_bytes=12345), dict(schema=2), dict(verified_prefix_bytes='16777216')]:
            data = self.data()
            data.update(fields)
            with self.assertRaises(Bloqueo):
                cap.calcular_recorte(data)

    def test_gpt_on_counterfeit_always_rejected(self):
        for mechanism in ('discard', 'alias'):
            data = self.data()
            data['mechanism'] = mechanism
            for sector in (512, 4096):
                for margin in (0, 1, 2):
                    with self.assertRaisesRegex(Bloqueo, 'gpt_primary_or_secondary_collision'):
                        cap.calcular_recorte(data, margin, 'gpt', sector)

    def test_gpt_both_reserves_and_secondary_collision(self):
        data = self.data(64 * cap.MIB)
        data.update(verdict='healthy', rc=0)
        for sector in (512, 4096):
            plan = cap.calcular_recorte(data, 0, 'gpt', sector)
            self.assertEqual(plan['safe_end_bytes'], 64 * cap.MIB)
            self.assertEqual(plan['partition_end_bytes'], 64 * cap.MIB - 16384 - sector)
            with self.assertRaises(Bloqueo):
                cap.calcular_recorte(data, 1, 'gpt', sector)
        with self.assertRaises(Bloqueo):
            cap.calcular_recorte(self.data(2 * cap.MIB, 2 * cap.MIB), 1, 'gpt')

    def test_mbr_address_limit(self):
        data = self.data((2 ** 32 + 2048) * 512, (2 ** 32 + 2048) * 512)
        data.update(verdict='healthy', rc=0)
        with self.assertRaisesRegex(Bloqueo, 'mbr_sector_limit'):
            cap.calcular_recorte(data, 0)

    def test_cli_plan_identity_no_medium_open_or_writes(self):
        with tempfile.TemporaryDirectory() as td:
            image = Path(td) / 'own.img'
            with image.open('wb') as f:
                f.truncate(64 * cap.MIB)
            data = self.data()
            data.update(path=str(image), identity=list(common.identidad(image.stat())),
                        block_identity=None, sector_bytes=512)
            report = Path(td) / 'measurement.json'
            report.write_text(json.dumps(data))
            argv = ['recortar', '--imagen', str(image), '--informe', str(report), '--dry-run', '--json']
            before = image.stat()
            output = io.StringIO()
            real_open = cap.os.open
            def only_report(path, flags):
                self.assertEqual(path, str(report))
                return real_open(path, flags)
            with mock.patch.object(cap.os, 'open', side_effect=only_report), mock.patch.object(common, 'ejecutar', side_effect=AssertionError('no command')), contextlib.redirect_stdout(output):
                self.assertEqual(cap.main(argv), 0)
            self.assertEqual(json.loads(output.getvalue())['safe_end_bytes'], 15 * cap.MIB)
            self.assertEqual(image.stat(), before)
            for field, value in [('path', '/other'), ('identity', []), ('advertised_bytes', 1), ('sector_bytes', 4096)]:
                wrong = dict(data)
                wrong[field] = value
                report.write_text(json.dumps(wrong))
                with contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(cap.main(argv), 2)
            report.write_text(json.dumps(data))
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(cap.main([x for x in argv if x != '--dry-run']), 2)
                self.assertEqual(cap.main(argv + ['--tabla', 'gpt']), 2)

    def test_report_nonregular_alias_and_oversize_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            image = Path(td) / 'own.img'
            with image.open('wb') as f:
                f.truncate(64 * cap.MIB)
            fifo = Path(td) / 'fifo'
            cap.os.mkfifo(str(fifo))
            oversized = Path(td) / 'large.json'
            with oversized.open('wb') as f:
                f.truncate(cap.MIB + 1)
            link = Path(td) / 'alias'
            cap.os.link(str(image), str(link))
            for report in (str(image), str(link), str(fifo), str(oversized), td):
                with contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(cap.main(['recortar', '--imagen', str(image), '--informe', report, '--dry-run']), 2)

    def test_menu_trim_plan_and_measure_cancellation(self):
        root = Path(__file__).resolve().parent
        with tempfile.TemporaryDirectory() as td:
            image = Path(td) / 'own.img'
            with image.open('wb') as f:
                f.truncate(64 * cap.MIB)
            report = Path(td) / 'measurement.json'
            data = self.data()
            data.update(path=str(image), identity=list(common.identidad(image.stat())), block_identity=None, sector_bytes=512)
            report.write_text(json.dumps(data))
            keys = '3\n2\n1\n%s\n%s\n1\n0\n0\n' % (image, report)
            r = subprocess.run(['bash', str(root / 'forge_media.sh'), '--dry-run'], input=keys, stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn('CLI: ./forge_media.sh --tipo recortar', r.stdout)
            self.assertIn('Plan: ', r.stdout)
            self.assertIn('solo plan, sin escrituras', r.stdout)
            r = subprocess.run(['bash', str(root / 'forge_media.sh')], input='3\n1\n', stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertNotIn('Plan: ', r.stdout)


if __name__ == '__main__':
    unittest.main()
