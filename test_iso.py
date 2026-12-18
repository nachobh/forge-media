import binascii
import contextlib
import io
import json
import os
from pathlib import Path
import stat
import struct
import tempfile
import unittest
from unittest import mock
import zipfile

import extras_iso as iso
import extras_iso_lectura as formats


def dual(number, width):
    return number.to_bytes(width, 'little') + number.to_bytes(width, 'big')


def record(lba, size, name, directory=False, rr=b''):
    header = bytearray(33)
    header[2:10] = dual(lba, 4)
    header[10:18] = dual(size, 4)
    header[25] = 2 if directory else 0
    header[28:32] = dual(1, 2)
    header[32] = len(name)
    rec = header + name + (b'\0' if not len(name) % 2 else b'') + rr
    rec[0] = len(rec)
    return rec


def name_rr(name):
    return b'NM' + bytes((len(name) + 5, 1, 0)) + name


def synthetic_iso(path, file_name=b'PAYLOAD.TXT;1', extra=b'', size=7, lba=21, rock_ridge=False):
    sector = formats.SECTOR
    data = bytearray(22 * sector)
    primary = bytearray(sector)
    primary[:7] = b'\x01CD001\x01'
    primary[80:88] = dual(22, 4)
    primary[120:124] = primary[124:128] = dual(1, 2)
    primary[128:132] = dual(sector, 2)
    primary[156:190] = record(20, sector, b'\0', True)
    data[16 * sector:17 * sector] = primary
    data[17 * sector:17 * sector + 7] = b'\xffCD001\x01'
    rr = b'SP\x07\x01\xbe\xef\0' if rock_ridge else b''
    tree = (record(20, sector, b'\0', True, rr) + record(20, sector, b'\1', True) +
            record(lba, size, file_name, rr=extra))
    data[20 * sector:20 * sector + len(tree)] = tree
    data[21 * sector:21 * sector + 7] = b'payload'
    path.write_bytes(data)
    return path


class IsoTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.out = self.root / 'out'

    def cli(self, *args):
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
            rc = iso.main(['iso', '--json'] + [str(arg) for arg in args])
        return rc, json.loads(out.getvalue()) if out.getvalue() else None, err.getvalue()

    def extract(self, path):
        return self.cli('--extraer', path, '--salida', self.out)

    def zip(self, entries, compression=zipfile.ZIP_STORED):
        path = self.root / 'zip-with-iso-extension.iso'
        with zipfile.ZipFile(str(path), 'w', compression) as archive:
            for name, body in entries:
                archive.writestr(name, body)
        return path

    def assert_rejected(self, path):
        code, data, error = self.extract(path)
        self.assertEqual(code, 2, error)
        self.assertIsNone(data)
        self.assertFalse(self.out.exists())
        self.assertFalse(list(self.root.glob('.forja-iso-*')))

    def test_extract_synthetic_iso_by_content_and_rock_ridge(self):
        path = synthetic_iso(self.root / 'archive.dat', extra=name_rr(b'Case preserved.txt'), rock_ridge=True)
        with mock.patch.object(iso, 'run_tool', side_effect=AssertionError('unexpected external extractor')):
            code, data, error = self.extract(path)
        self.assertEqual(code, 0, error)
        self.assertEqual(data['format'], 'iso9660')
        self.assertEqual(data['bytes'], 7)
        self.assertEqual((self.out / 'Case preserved.txt').read_bytes(), b'payload')

    def test_extract_zip_by_content_with_explicit_and_implicit_directories(self):
        big = b'abc' * (1 << 20)
        path = self.zip([('dir/nested.txt', big), ('dir/', b''), ('empty/', b''), ('zero', b'')],
                        compression=zipfile.ZIP_DEFLATED)
        code, data, error = self.extract(path)
        self.assertEqual(code, 0, error)
        self.assertEqual((data['format'], data['entries'], data['bytes']), ('zip', 4, len(big)))
        self.assertEqual((self.out / 'dir' / 'nested.txt').read_bytes(), big)
        self.assertTrue((self.out / 'empty').is_dir())
        self.assertEqual((self.out / 'zero').stat().st_size, 0)

    def test_zip_paths_are_checked_before_copy(self):
        for names in [('../escape',), ('/abs',), ('C:\\bad',), ('z//x',), ('z/./x',),
                      ('data.',), ('aux.txt',), ('One', 'one'), ('Parent', 'parent/child'),
                      ('é/a', 'e\u0301/b')]:
            with self.subTest(names=names):
                path = self.zip([('first', b'normal')] + [(name, b'bad') for name in names])
                with mock.patch.object(iso, 'copy', side_effect=AssertionError('preflight did not run first')):
                    self.assert_rejected(path)
        self.assertFalse((self.root / 'escape').exists())

    def test_zip_refuses_symlinks_fifos_and_devices(self):
        for mode in (stat.S_IFLNK, stat.S_IFIFO, stat.S_IFBLK, stat.S_IFCHR):
            with self.subTest(mode=mode):
                special = zipfile.ZipInfo('link')
                special.create_system = 3
                special.external_attr = (mode | 0o777) << 16
                self.assert_rejected(self.zip([(special, b'../outside')]))

    def test_iso_rejects_traversal_links_bad_extents_hardlinks_and_continuation_cycle(self):
        bad = self.root / 'bad.dat'
        for options in [dict(file_name=b'../BAD;1'), dict(extra=name_rr(b'../x'), rock_ridge=True),
                        dict(extra=b'SL\x05\x01\0', rock_ridge=True),
                        dict(extra=b'CL\x0c\x01' + dual(20, 4), rock_ridge=True),
                        dict(extra=b'PX\x24\x01' + dual(stat.S_IFREG | 0o644, 4) + dual(2, 4) +
                             dual(0, 4) * 2, rock_ridge=True), dict(size=1 << 25), dict(lba=90)]:
            with self.subTest(options=options):
                self.assert_rejected(synthetic_iso(bad, **options))
        ce = b'CE\x1c\x01' + dual(21, 4) + dual(128, 4) + dual(28, 4)
        synthetic_iso(bad, extra=ce, rock_ridge=True)
        with bad.open('r+b') as file:
            file.seek(21 * formats.SECTOR + 128)
            file.write(ce)
        self.assert_rejected(bad)

    def test_size_limits_space_and_crc_or_forged_deflated_length(self):
        path = self.zip([('payload', b'AAAA')], zipfile.ZIP_DEFLATED)
        with mock.patch.object(formats, 'FAT_MAX', 3):
            self.assert_rejected(path)
        with mock.patch.object(formats, 'MAX_TOTAL', 3):
            self.assert_rejected(path)
        self.assertEqual(formats.FAT_MAX, 0xffffffff)
        with self.assertRaises(formats.Unsafe):
            formats.Manifest().add(('payload',), False, 0x100000000)
        with mock.patch.object(iso.os, 'statvfs', return_value=mock.Mock(f_frsize=4096, f_bavail=0)):
            self.assert_rejected(path)
        blob = bytearray(path.read_bytes())
        central = blob.index(b'PK\x01\x02')
        struct.pack_into('<I', blob, central + 16, binascii.crc32(b'AAA'))
        struct.pack_into('<I', blob, central + 24, 3)  # CRC matches a forged smaller length.
        path.write_bytes(blob)
        self.assert_rejected(path)

    def test_output_is_fresh_and_never_replaces_in_race(self):
        path = self.zip([('a', b'b')])
        self.out.mkdir()
        (self.out / 'sentinel').write_bytes(b'original')
        rc, _, _ = self.extract(path)
        self.assertEqual(rc, 2)
        self.assertEqual((self.out / 'sentinel').read_bytes(), b'original')
        (self.out / 'sentinel').unlink()
        self.out.rmdir()
        real_publish = iso.publish

        def race(*args):
            self.out.mkdir()
            return real_publish(*args)

        with mock.patch.object(iso, 'publish', side_effect=race):
            rc, _, _ = self.extract(path)
        self.assertEqual(rc, 2)
        self.assertEqual(list(self.out.iterdir()), [])
        self.assertFalse(list(self.root.glob('.forja-iso-*')))

    def test_reject_host_links_and_fifo_without_opening_contents(self):
        path = self.zip([('a', b'b')])
        symlink = self.root / 'alias'
        symlink.symlink_to(path)
        self.assert_rejected(symlink)
        symlink.unlink()
        os.link(str(path), str(symlink))
        self.assert_rejected(symlink)
        self.assert_rejected(path)
        os.mkfifo(str(self.root / 'pipe'))
        self.assert_rejected(self.root / 'pipe')
        alias = self.root / 'ancestor'
        alias.symlink_to(self.root, target_is_directory=True)
        self.assert_rejected(alias / 'pipe')

    def test_tree_link_blocks_before_grub_launch(self):
        tree = self.root / 'tree'
        tree.mkdir()
        (tree / 'alias').symlink_to(self.root, target_is_directory=True)
        with mock.patch.object(iso, 'tool', return_value='/fixture/tool'), mock.patch.object(iso, 'TARGETS', ()), \
                mock.patch.object(iso, 'run_tool', side_effect=AssertionError('grub saw untrusted paths')):
            code, _, error = self.cli('--arbol', tree, '--salida', self.out)
        self.assertEqual(code, 2, error)
        self.assertFalse(self.out.exists())

    def test_dry_runs_are_metadata_only_even_without_tools(self):
        blank = self.root / 'garbage'
        blank.write_bytes(b'not even an archive')
        with mock.patch.object(iso, 'regular', side_effect=AssertionError('opened target')), \
                mock.patch.object(iso, 'tool', side_effect=AssertionError('checked executable')), \
                mock.patch.object(iso.tempfile, 'TemporaryDirectory', side_effect=AssertionError('staged')):
            operations = [('--extraer', blank, '--salida', self.out), ('--inspeccionar', blank),
                          ('--autoentrada', self.root), ('--arbol', self.root, '--salida', self.root.parent / self.root.name[1:])]
            for operation in operations:
                with self.subTest(operation=operation):
                    rc, plan, err = self.cli('--dry-run', *operation)
                    self.assertEqual(rc, 0, err)
                    self.assertTrue(plan['dry_run'])
        self.assertFalse(self.out.exists())

    def test_explicit_options_missing_tool_and_negative_report(self):
        path = synthetic_iso(self.root / 'base.dat')
        for args in [('--extraer', path), ('--inspeccionar', path, '--salida', self.out),
                     ('--extraer', path, '--salida', path), ('--extr', path, '--salida', self.out)]:
            self.assertEqual(self.cli(*args)[0], 2)
        with mock.patch.object(iso, 'tool', return_value=None):
            rc, _, error = self.cli('--inspeccionar', path)
            self.assertEqual(rc, 2)
            self.assertIn('xorriso', error)
        with mock.patch.object(iso, 'tool', return_value='/fixture/xorriso'), \
                mock.patch.object(iso, 'run_tool', return_value=mock.Mock(
                    stdout=b'', stderr=b'xorriso : NOTE : No El Torito information was loaded')):
            rc, data, error = self.cli('--inspeccionar', path)
        self.assertEqual(rc, 1, error)
        self.assertEqual(data['el_torito'], [])
        with self.assertRaises(iso.IsoError):
            iso.parse_report(b'El Torito boot img : broken')

    def test_autoentry_unknown_iso_and_zip_only_inventory(self):
        path = synthetic_iso(self.root / 'unknown.img')
        self.zip([('boot/grub/grub.cfg', iso.PROFILE_CONFIG)])
        rc, data, error = self.cli('--autoentrada', self.root)
        self.assertEqual(rc, 3, error)
        self.assertEqual({row['format'] for row in data['inventory']}, {'zip', 'iso9660'})
        self.assertTrue(all(row['profile'] is None and 'grub' not in row for row in data['inventory']))


if __name__ == '__main__':
    unittest.main()
