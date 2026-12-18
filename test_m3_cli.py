"""M3 shell dispatch, language smoke, metadata geometry and rc contract."""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import unittest
from unittest import mock

import extras_particiones as m
from fixtures_m1 import Banco, dos
from test_imagen import ImageCase, TTY


class M3Shell(Banco):
    def shell(self, args, data=''):
        return subprocess.run(['bash', str(Path(__file__).parent / 'forge_media.sh')] + args,
                              input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              universal_newlines=True, timeout=30)

    def test_all_new_dispatch_plans_both_languages(self):
        modes = [('disenar', []), ('formatear', ['--formato', 'ext4', '--particion', '1']),
                 ('imagen', ['--extraer', '1', '--salida', str(self.root / 'out')]),
                 ('importar', ['--importar', '1', str(self.image)]),
                 ('vbr', ['--particion', '1'])]
        for lang in ('es', 'en'):
            for mode, flags in modes:
                if mode == 'importar':
                    source = self.root / 'source.raw'
                    source.write_bytes(b'X' * 512)
                    flags = ['--importar', '1', str(source)]
                result = self.shell(['--lang', lang, '--tipo', mode, '--imagen', str(self.image), '--dry-run'] + flags)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('Sin leer contenido' if lang == 'es' else 'No content reads', result.stdout)

    def test_partition_menu_and_cancel_en(self):
        result = self.shell(['--lang', 'en', '--dry-run'], '4\n2\n0\n0\n0\n')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('format partition', result.stdout)
        self.assertIn('Target:', result.stderr)

    def test_formatear_menu_plan(self):
        result = self.shell(['--dry-run'], '4\n2\n1\n%s\n1\next4\n0\n0\n' % self.image)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('CLI: ./forge_media.sh --tipo formatear', result.stdout)
        self.assertIn('Plan:', result.stdout)


class M3Contract(ImageCase):
    def test_logical_512_physical_4096(self):
        dos(self.image)
        self.size = os.stat(self.image).st_size
        rc, out, err = self.run_cli(['disenar', '--sector-fisico', '4096'], self.phrase('DISENAR'), table=False)
        self.assertEqual(rc, 0, err)
        data = json.loads(out)
        self.assertEqual((data['logical_sector'], data['physical_sector']), (512, 4096))
        self.assertEqual(data['partitions'][0]['start_bytes'], 2048 * 512)

    def test_unreadable_design_rc3(self):
        bad = dict(errors=['table_read_error'], details=[dict(code='table_read_error')], script='')
        with mock.patch.object(m, 'design', return_value=bad):
            rc, _, _ = self.run_cli(['disenar'], self.phrase('DISENAR'), table=False)
        self.assertEqual(rc, 3)

    def test_plain_design_is_sfdisk_not_result_wrapper(self):
        dos(self.image)
        self.size = os.stat(self.image).st_size
        out, err = io.StringIO(), TTY()
        with mock.patch.object(m.sys, 'stdin', TTY(self.phrase('DISENAR'))), mock.patch.object(m.sys, 'stderr', err), contextlib.redirect_stdout(out):
            rc = m.main(['disenar', '--imagen', self.image])
        self.assertEqual(rc, 0, err.getvalue())
        self.assertTrue(out.getvalue().startswith('label: dos\n'))

    def test_hidden_backing_kernel_identity_double(self):
        expected = m.signature(os.stat(self.image))
        row = {'back-ino': expected[1], 'back-maj:min': '%d:%d' % (os.major(expected[0]), os.minor(expected[0]))}
        result = mock.Mock(returncode=0, stdout=json.dumps({'loopdevices': [row]}).encode())
        with mock.patch.object(m.os.path, 'isdir', return_value=True), mock.patch.object(m.os, 'listdir', return_value=['loop7']), mock.patch('builtins.open', mock.mock_open(read_data='/unavailable-backing-forja-test\n')), mock.patch.object(m.common, 'disponible', return_value='/trusted/losetup'), mock.patch.object(m, 'run_tool', return_value=result):
            with self.assertRaisesRegex(m.common.Bloqueo, 'image_attached_to_loop'):
                self.real_unattached(self.image, expected)
