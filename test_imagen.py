"""M3 copies: all fixtures are ordinary files, never host inventories/blocks."""
import contextlib
import hashlib
import io
import json
import os
import struct
import tempfile
import unittest
from unittest import mock

import extras_particiones as m


class TTY(io.StringIO):
    def isatty(self):
        return True


class ImageCase(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.TemporaryDirectory(prefix='forja-test-m3-')
        self.addCleanup(self.work.cleanup)
        self.env = mock.patch.dict(os.environ, {'HOME': self.work.name,
                                               'XDG_CONFIG_HOME': os.path.join(self.work.name, 'config'),
                                               'XDG_STATE_HOME': os.path.join(self.work.name, 'state'),
                                               'FORGE_LANG': 'es'})
        self.env.start()
        self.addCleanup(self.env.stop)
        # Never inventory the host's loops in a unit test.
        self.real_unattached = m.unattached
        self.loop_guard = mock.patch.object(m, 'unattached', return_value=None)
        self.loop_guard.start()
        self.addCleanup(self.loop_guard.stop)
        self.image = os.path.join(self.work.name, 'disk.img')
        self.source = os.path.join(self.work.name, 'source.img')
        self.output = os.path.join(self.work.name, 'out.img')
        self.start, self.length = 4096, 8192
        self.make_image()

    def make_image(self, start=None, length=None):
        self.start = self.start if start is None else start
        self.length = self.length if length is None else length
        with open(self.image, 'wb') as f:
            f.write(b'P' * self.start)
            f.write(b'X' * self.length)
            f.write(b'S' * 4096)
        self.size = os.stat(self.image).st_size

    def table(self, fd, size, sector):
        return dict(table='dos', errors=[], script='label: dos\n',
                    partitions=[dict(index=1, start=self.start // sector,
                                     sectors=self.length // sector, type='83')])

    def phrase(self, action, destructive=False, source=False):
        value = '%s %s %d\n' % (action, os.path.basename(self.image), self.size)
        if destructive:
            value += 'VACIO\n'
        if source:
            value += 'IMPORTAR %s %d\n' % (os.path.basename(self.source), os.stat(self.source).st_size)
        return value

    def run_cli(self, argv, answers='', table=True):
        out, err = io.StringIO(), TTY()
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(m.sys, 'stdin', TTY(answers)))
            stack.enter_context(mock.patch.object(m.sys, 'stderr', err))
            stack.enter_context(contextlib.redirect_stdout(out))
            if table:
                stack.enter_context(mock.patch.object(m, 'design', side_effect=self.table))
            rc = m.main(argv + ['--imagen', self.image, '--json'])
        return rc, out.getvalue(), err.getvalue()

    def image_bytes(self):
        with open(self.image, 'rb') as f:
            return f.read()

    def assert_exterior(self):
        data = self.image_bytes()
        self.assertEqual(data[:self.start], b'P' * self.start)
        self.assertEqual(data[self.start + self.length:], b'S' * 4096)
        self.assertEqual(len(data), self.size)


class ImageTests(ImageCase):
    def test_dd_extract_real_size_hash(self):
        rc, out, err = self.run_cli(['imagen', '--extraer', '1', '--salida', self.output], self.phrase('IMAGEN'))
        self.assertEqual(rc, 0, err)
        with open(self.output, 'rb') as f:
            self.assertEqual(f.read(), b'X' * self.length)
        self.assertEqual(json.loads(out)['sha256'], hashlib.sha256(b'X' * self.length).hexdigest())
        self.assert_exterior()

    def test_import_alias_real_stream_and_reread(self):
        with open(self.source, 'wb') as f:
            f.write(b'Z' * self.length)
        rc, out, err = self.run_cli(['importar', self.source, '--particion', '1'], self.phrase('IMPORTAR', True, True))
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.image_bytes()[self.start:self.start + self.length], b'Z' * self.length)
        self.assertTrue(json.loads(out)['verified'])
        self.assert_exterior()

    def test_import_size_mismatch_unchanged(self):
        before = self.image_bytes()
        with open(self.source, 'wb') as f:
            f.write(b'Z' * (self.length + 512))
        rc, _, _ = self.run_cli(['imagen', '--importar', '1', self.source], self.phrase('IMPORTAR', True, True))
        self.assertEqual(rc, 2)
        self.assertEqual(self.image_bytes(), before)

    def test_import_smaller_preserves_partition_tail(self):
        with open(self.source, 'wb') as f:
            f.write(b'Z' * 512)
        rc, _, err = self.run_cli(['imagen', '--importar', '1', self.source], self.phrase('IMPORTAR', True, True))
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.image_bytes()[self.start:self.start + self.length], b'Z' * 512 + b'X' * (self.length - 512))
        self.assert_exterior()

    def test_import_write_reread_detects_discard(self):
        with open(self.source, 'wb') as f:
            f.write(b'Z' * self.length)
        original = m.copy_range
        def discard(source, target, offset, length, destination=0):
            if destination == self.start:
                return
            return original(source, target, offset, length, destination)
        with mock.patch.object(m, 'copy_range', side_effect=discard):
            rc, _, err = self.run_cli(['imagen', '--importar', '1', self.source], self.phrase('IMPORTAR', True, True))
        self.assertEqual(rc, 3, err)
        self.assert_exterior()

    def test_extraction_short_output_is_incomplete(self):
        with mock.patch.object(m, 'run_tool', return_value=mock.Mock(returncode=0)):
            rc, _, _ = self.run_cli(['imagen', '--extraer', '1', '--salida', self.output], self.phrase('IMAGEN'))
        self.assertEqual(rc, 3)

    def test_dry_run_no_content_tools_or_temporaries(self):
        with mock.patch.object(m.os, 'open', side_effect=AssertionError('content open')), \
                mock.patch.object(m.tempfile, 'TemporaryDirectory', side_effect=AssertionError('temporary')), \
                mock.patch.object(m, 'run_tool', side_effect=AssertionError('tool')):
            rc, out, _ = self.run_cli(['formatear', '--formato', 'ext4', '--particion', '1', '--dry-run'])
        self.assertEqual(rc, 0)
        self.assertTrue(json.loads(out)['plan_only'])

    def test_no_tty_no_read(self):
        with mock.patch.object(m.sys, 'stdin', io.StringIO()), mock.patch.object(m.os, 'open', side_effect=AssertionError('open')):
            # Call directly: run_cli intentionally supplies a TTY double.
            with contextlib.redirect_stderr(io.StringIO()):
                rc = m.main(['imagen', '--imagen', self.image, '--extraer', '1', '--salida', self.output])
        self.assertEqual(rc, 2)

    def test_hardlink_symlink_alias_and_metal_rejected(self):
        link = os.path.join(self.work.name, 'link')
        os.link(self.image, link)
        self.assertEqual(self.run_cli(['disenar', '--dry-run'])[0], 2)
        os.unlink(link)
        os.symlink(self.image, link)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(m.main(['disenar', '--imagen', link, '--dry-run']), 2)
            self.assertEqual(m.main(['formatear', '--dispositivo', '/dev/sda', '--formato', 'ext4', '--particion', '1']), 2)
        self.assertEqual(self.run_cli(['imagen', '--importar', '1', self.image, '--dry-run'])[0], 2)

    def test_attached_loop_and_unknown_backing_fail_closed(self):
        expected = m.signature(os.stat(self.image))
        with mock.patch.object(m.os.path, 'isdir', return_value=True), mock.patch.object(m.os, 'listdir', return_value=['loop7', 'sda']), mock.patch('builtins.open', mock.mock_open(read_data=self.image + '\n')):
            with self.assertRaisesRegex(m.common.Bloqueo, 'image_attached_to_loop'):
                self.real_unattached(self.image, expected)
        with mock.patch.object(m.os.path, 'isdir', return_value=True), mock.patch.object(m.os, 'listdir', return_value=['loop7']), mock.patch('builtins.open', mock.mock_open(read_data='/unavailable-backing-forja-test\n')), mock.patch.object(m.common, 'disponible', return_value=None):
            with self.assertRaisesRegex(m.common.Bloqueo, 'loop_graph_incomplete'):
                self.real_unattached(self.image, expected)

    def test_final_guard_failure_never_publishes_success(self):
        with mock.patch.object(m, 'unattached', side_effect=[None, m.common.Bloqueo('image_attached_to_loop')]):
            rc, out, _ = self.run_cli(['imagen', '--extraer', '1', '--salida', self.output], self.phrase('IMAGEN'))
        self.assertEqual(rc, 2)
        self.assertEqual(out, '')

    def test_replacement_after_consent_is_blocked(self):
        old = os.stat(self.image)
        other = os.path.join(self.work.name, 'other')
        with open(other, 'wb') as f:
            f.write(b'Q' * self.size)
        os.replace(other, self.image)
        with self.assertRaises(m.common.Bloqueo):
            with m.opened(self.image, old, True):
                self.fail('accepted replaced target')

    def test_source_partition_63_and_aligned_not_guessed(self):
        for lba in (63, 2048):
            with self.subTest(lba=lba):
                start = lba * 512
                with open(self.source, 'wb') as f:
                    f.write(b'\0' * start + b'Z' * self.length)
                original_extent = m.extent
                def source_extent(fd, size, sector, number=None, start=None, length=None):
                    if size == os.stat(self.source).st_size:
                        self.assertEqual(number, 2)
                        return lba * 512, self.length
                    return original_extent(fd, size, sector, number, start, length)
                with mock.patch.object(m, 'extent', side_effect=source_extent):
                    rc, _, err = self.run_cli(['imagen', '--importar', '1', self.source, '--origen-particion', '2'], self.phrase('IMPORTAR', True, True))
                self.assertEqual(rc, 0, err)
                self.assert_exterior()

    def test_real_table_api_import_63_and_2048(self):
        def write_mbr(path, lba):
            b = bytearray(512)
            b[450] = 0x83
            struct.pack_into('<II', b, 454, lba, self.length // 512)
            b[510:] = b'\x55\xaa'
            with open(path, 'r+b') as f:
                f.write(b)
        for lba in (63, 2048):
            with self.subTest(lba=lba):
                self.make_image(lba * 512, 8192)
                write_mbr(self.image, lba)
                before = self.image_bytes()
                with open(self.source, 'wb') as f:
                    f.write(b'\0' * self.start + b'Z' * self.length)
                write_mbr(self.source, lba)
                rc, _, err = self.run_cli(['imagen', '--importar', '1', self.source, '--origen-particion', '1'], self.phrase('IMPORTAR', True, True), table=False)
                self.assertEqual(rc, 0, err)
                after = self.image_bytes()
                self.assertEqual(after[:self.start], before[:self.start])
                self.assertEqual(after[self.start:self.start + self.length], b'Z' * self.length)
                self.assertEqual(after[self.start + self.length:], before[self.start + self.length:])
                rc, out, err = self.run_cli(['disenar'], self.phrase('DISENAR'), table=False)
                self.assertEqual(rc, 0, err)
                self.assertIn('start=%d' % lba, json.loads(out)['script'])

    def test_invalid_table_negative_design_and_blocked_mutation(self):
        self.assertEqual(self.run_cli(['disenar'], self.phrase('DISENAR'), table=False)[0], 1)
        before = self.image_bytes()
        self.assertEqual(self.run_cli(['formatear', '--formato', 'ext4', '--particion', '1'], self.phrase('FORMATEAR', True), table=False)[0], 2)
        self.assertEqual(self.image_bytes(), before)

    def test_cancel_second_phrase(self):
        before = self.image_bytes()
        rc, _, _ = self.run_cli(['formatear', '--formato', 'ext4', '--particion', '1'], self.phrase('FORMATEAR') + 'NO\n')
        self.assertEqual(rc, 2)
        self.assertEqual(self.image_bytes(), before)


if __name__ == '__main__':
    unittest.main()
