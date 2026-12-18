"""Bounded mkfs on private regular partitions, with real e2fsprogs smoke."""
import json
import os
import struct
import unittest
from unittest import mock

import extras_particiones as m
from test_imagen import ImageCase


class FormatTests(ImageCase):
    def fake_tool(self, argv, size=0, pass_fds=()):
        self.assertNotEqual(argv[-1], self.image)
        self.assertEqual(os.stat(os.path.dirname(argv[-1])).st_mode & 0o777, 0o700)
        self.assertEqual(os.stat(argv[-1]).st_size, self.length)
        if 'mkfs' in argv[0]:
            with open(argv[-1], 'r+b') as f:
                f.seek(1024)
                sb = bytearray(1024)
                struct.pack_into('<I', sb, 4, self.length // 1024)
                sb[56:58] = b'\x53\xef'
                sb[104:120] = b'U' * 16
                f.write(sb)
        return mock.Mock(returncode=0, stdout=b'TYPE=ext4\nUUID=55555555-5555-5555-5555-555555555555\n')

    def test_ext4_private_bounded_tool_double(self):
        with mock.patch.object(m.common, 'disponible', side_effect=lambda n: '/trusted/' + n), mock.patch.object(m, 'run_tool', side_effect=self.fake_tool) as tools:
            rc, out, err = self.run_cli(['formatear', '--formato', 'ext4', '--particion', '1'], self.phrase('FORMATEAR', True))
        self.assertEqual(rc, 0, err)
        self.assertEqual(tools.call_count, 3)
        self.assertEqual(json.loads(out)['filesystem_uuid'], (b'U' * 16).hex())
        self.assert_exterior()

    def test_blkid_disagreement_preserves_image(self):
        before = self.image_bytes()
        def tools(argv, size=0, pass_fds=()):
            result = self.fake_tool(argv, size, pass_fds)
            if 'blkid' in argv[0]:
                result.stdout = b'TYPE=ext2\nUUID=55555555-5555-5555-5555-555555555555\n'
            return result
        with mock.patch.object(m.common, 'disponible', side_effect=lambda n: '/trusted/' + n), mock.patch.object(m, 'run_tool', side_effect=tools):
            rc, _, err = self.run_cli(['formatear', '--formato', 'ext4', '--particion', '1'], self.phrase('FORMATEAR', True))
        self.assertEqual(rc, 2, err)
        self.assertEqual(self.image_bytes(), before)

    def test_missing_tool_blocks_without_writes(self):
        before = self.image_bytes()
        with mock.patch.object(m.common, 'disponible', return_value=None):
            rc, _, err = self.run_cli(['formatear', '--formato', 'ext4', '--particion', '1'], self.phrase('FORMATEAR', True))
        self.assertEqual(rc, 2)
        self.assertIn('mkfs.ext4', err)
        self.assertEqual(self.image_bytes(), before)

    def test_failed_mkfs_preserves_original(self):
        before = self.image_bytes()
        with mock.patch.object(m.common, 'disponible', return_value='/trusted/tool'), mock.patch.object(m, 'run_tool', return_value=mock.Mock(returncode=1)):
            rc, _, _ = self.run_cli(['formatear', '--formato', 'ext2', '--desde', str(self.start), '--bytes', str(self.length)], self.phrase('FORMATEAR', True))
        self.assertEqual(rc, 3)
        self.assertEqual(self.image_bytes(), before)

    def test_interruption_private_work_cleanup_and_original_intact(self):
        import signal
        before = self.image_bytes()
        paths = []
        def stop(argv, size=0, pass_fds=()):
            paths.append(argv[-1])
            os.kill(os.getpid(), signal.SIGTERM)
        with mock.patch.object(m.common, 'disponible', return_value='/trusted/tool'), mock.patch.object(m, 'run_tool', side_effect=stop):
            rc, _, _ = self.run_cli(['formatear', '--formato', 'ext4', '--particion', '1'], self.phrase('FORMATEAR', True))
        self.assertEqual(rc, 3)
        self.assertEqual(self.image_bytes(), before)
        self.assertTrue(paths)
        self.assertFalse(os.path.exists(os.path.dirname(paths[0])))

    def test_timeout_preserves_original(self):
        before = self.image_bytes()
        with mock.patch.object(m.common, 'disponible', return_value='/trusted/tool'), mock.patch.object(m, 'run_tool', side_effect=m.subprocess.TimeoutExpired('mkfs', 1)):
            rc, _, _ = self.run_cli(['formatear', '--formato', 'ext4', '--particion', '1'], self.phrase('FORMATEAR', True))
        self.assertEqual(rc, 3)
        self.assertEqual(self.image_bytes(), before)

    def test_bounds_and_mixed_selector_rejected(self):
        for selector in (['--particion', '1', '--desde', '0'], ['--desde', '1', '--bytes', '512'], ['--desde', '0', '--bytes', str(self.size + 512)]):
            self.assertEqual(self.run_cli(['formatear', '--formato', 'ext4', '--dry-run'] + selector)[0], 2)

    @unittest.skipUnless(m.common.disponible('mkfs.ext4') and m.common.disponible('e2fsck'), 'e2fsprogs missing')
    def test_real_ext4_and_ext2_private_format(self):
        for fmt in ('ext4', 'ext2'):
            with self.subTest(format=fmt):
                self.make_image(1024 * 1024, 16 * 1024 * 1024)
                rc, out, err = self.run_cli(['formatear', '--formato', fmt, '--desde', str(self.start), '--bytes', str(self.length)], self.phrase('FORMATEAR', True))
                self.assertEqual(rc, 0, err)
                result = json.loads(out)
                self.assertTrue(result['verified'])
                self.assertNotEqual(result['filesystem_uuid'], '0' * 32)
                self.assert_exterior()

    @unittest.skipUnless(m.common.disponible('mkfs.fat') and m.common.disponible('fsck.fat'), 'dosfstools missing')
    def test_real_fat32_hidden_and_exterior(self):
        self.make_image(1024 * 1024, 64 * 1024 * 1024)
        rc, out, err = self.run_cli(['formatear', '--formato', 'fat32', '--desde', str(self.start), '--bytes', str(self.length)], self.phrase('FORMATEAR', True))
        self.assertEqual(rc, 0, err)
        self.assertTrue(json.loads(out)['verified'])
        with open(self.image, 'rb') as f:
            f.seek(self.start)
            info = m.bpb(f.read(512), self.length, 512)
        self.assertEqual(info['hidden'], self.start // 512)
        self.assertEqual(info['kind'], 'fat32')
        self.assert_exterior()

    def test_subprocess_c_locale_and_timeout(self):
        with mock.patch.object(m.subprocess, 'run', return_value=mock.Mock(returncode=0)) as run:
            m.run_tool(['/trusted/mkfs.ext4', 'PRIVATE'], 8192)
        kwargs = run.call_args[1]
        self.assertEqual(kwargs['env']['LC_ALL'], 'C')
        self.assertGreater(kwargs['timeout'], 0)
        self.assertEqual(kwargs['env']['PATH'], m.common.PATH)


if __name__ == '__main__':
    unittest.main()
