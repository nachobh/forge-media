"""Synthetic legacy FAT BPBs; never fixtures with third-party boot code."""
import hashlib
import json
import os
import struct
import unittest
from unittest import mock

import extras_particiones as m
from test_imagen import ImageCase


def boot(hidden=8, sector=512, total=8192):
    b = bytearray(sector)
    b[:3] = b'\xeb\x3c\x90'
    b[3:11] = b'MSDOS5.0'
    struct.pack_into('<H', b, 11, sector)
    b[13] = 1
    struct.pack_into('<H', b, 14, 1)
    b[16] = 2
    struct.pack_into('<H', b, 17, 512)
    struct.pack_into('<H', b, 19, total)
    b[21] = 0xf8
    struct.pack_into('<H', b, 22, 32)
    struct.pack_into('<I', b, 28, hidden)
    b[54:62] = b'FAT16   '
    b[510:512] = b'\x55\xaa'
    return bytes(b)


class VBRTests(ImageCase):
    def setUp(self):
        super().setUp()
        self.make_image(4096, 8192 * 512)
        self.raw = boot()
        self.sha = hashlib.sha256(self.raw).hexdigest()
        with open(self.image, 'r+b') as f:
            f.seek(self.start)
            f.write(self.raw)

    def test_import_legacy_63_to_aligned_mib_explicit_bpb_patch(self):
        def mbr(lba):
            value = bytearray(512)
            value[450] = 6
            struct.pack_into('<II', value, 454, lba, self.length // 512)
            value[510:] = b'\x55\xaa'
            return value
        self.make_image(2048 * 512, 8192 * 512)
        with open(self.image, 'r+b') as f:
            f.write(mbr(2048))
        before = self.image_bytes()
        raw = boot(hidden=63)
        with open(self.source, 'wb') as f:
            f.truncate(63 * 512 + self.length)
            f.write(mbr(63))
            f.seek(63 * 512)
            f.write(raw)
        with open(self.source, 'rb') as f:
            original_source = f.read()
        args = ['imagen', '--importar', '1', self.source, '--origen-particion', '1']
        rc, _, _ = self.run_cli(args, self.phrase('IMPORTAR', True, True), table=False)
        self.assertEqual(rc, 2)
        self.assertEqual(self.image_bytes(), before)
        options = ['--ajustar-bpb', '--preimagen', hashlib.sha256(raw).hexdigest()]
        rc, out, err = self.run_cli(args + options, self.phrase('IMPORTAR', True, True), table=False)
        self.assertEqual(rc, 0, err)
        after = self.image_bytes()
        self.assertEqual(after[:self.start], before[:self.start])
        self.assertEqual(after[self.start + self.length:], before[self.start + self.length:])
        patched = after[self.start:self.start + 512]
        self.assertEqual(struct.unpack_from('<I', patched, 28)[0], 2048)
        self.assertTrue(set(json.loads(out)['diff_offsets']) <= set(range(28, 32)))
        with open(self.source, 'rb') as f:
            self.assertEqual(f.read(), original_source)

    def test_patch_only_whitelisted_offsets_and_preserve_exterior(self):
        before = self.image_bytes()
        rc, out, err = self.run_cli(['vbr', 'escribir', '--particion', '1', '--perfil', 'win95', '--ocultos', '8', '--preimagen', self.sha], self.phrase('VBR', True))
        self.assertEqual(rc, 0, err)
        after = self.image_bytes()
        changed = [i - self.start for i in range(len(after)) if before[i] != after[i]]
        self.assertTrue(changed)
        self.assertTrue(set(changed) <= set(range(3, 11)))
        self.assertEqual(json.loads(out)['diff_offsets'], changed)
        self.assert_exterior()

    def test_read_hash_and_export(self):
        rc, out, err = self.run_cli(['vbr', 'leer', '--particion', '1'], self.phrase('VBR'))
        self.assertEqual(rc, 0, err)
        self.assertEqual(json.loads(out)['sha256'], self.sha)
        rc, _, err = self.run_cli(['vbr', 'leer', '--desde', str(self.start), '--salida', self.output], self.phrase('VBR'))
        self.assertEqual(rc, 0, err)
        with open(self.output, 'rb') as f:
            self.assertEqual(f.read(), self.raw)

    def test_bad_vbr_read_is_negative_not_success(self):
        with open(self.image, 'r+b') as f:
            f.seek(self.start + 510)
            f.write(b'\0\0')
        rc, out, err = self.run_cli(['vbr', 'leer', '--particion', '1'], self.phrase('VBR'))
        self.assertEqual(rc, 1, err)
        self.assertFalse(json.loads(out)['verified'])

    def test_wrong_preimage_or_missing_blocks_unchanged(self):
        before = self.image_bytes()
        for extra in ([], ['--preimagen', '0' * 64]):
            rc, _, _ = self.run_cli(['vbr', 'escribir', '--particion', '1', '--perfil', 'win311'] + extra, self.phrase('VBR', True))
            self.assertEqual(rc, 2)
            self.assertEqual(self.image_bytes(), before)

    def test_bad_jump_oem_bpb_signature_rejected(self):
        for pos, byte in ((0, 0x90), (1, 0), (3, 0), (12, 0), (13, 3), (16, 0), (510, 0)):
            bad = bytearray(self.raw)
            bad[pos] = byte
            with self.subTest(offset=pos), self.assertRaises(m.common.Bloqueo):
                m.bpb(bytes(bad), self.length, 512)

    def test_code_and_jump_never_changed(self):
        patched, diff = m.patch_vbr(self.raw, self.length, 512, self.start, self.sha, hidden=8, total=8192, profile='win95')
        self.assertEqual(patched[:3], self.raw[:3])
        self.assertEqual(patched[62:], self.raw[62:])
        self.assertTrue(set(diff) <= set(range(3, 11)))

    def test_hidden_and_total_bounds(self):
        for values in ({'hidden': 63}, {'total': 999999}, {'total': 0}):
            with self.subTest(values=values), self.assertRaises(m.common.Bloqueo):
                m.patch_vbr(self.raw, self.length, 512, self.start, self.sha, **values)

    def test_fat_import_hidden_mismatch_blocks(self):
        with open(self.source, 'wb') as f:
            f.truncate(self.length)
            f.write(boot(hidden=63))
        before = self.image_bytes()
        rc, _, _ = self.run_cli(['imagen', '--importar', '1', self.source], self.phrase('IMPORTAR', True, True))
        self.assertEqual(rc, 2)
        self.assertEqual(self.image_bytes(), before)

    def test_4kn_bpb_and_patch(self):
        raw = boot(hidden=1, sector=4096, total=8192)
        patched, diff = m.patch_vbr(raw, 8192 * 4096, 4096, 4096, hashlib.sha256(raw).hexdigest(), profile='win95')
        self.assertEqual(len(patched), 4096)
        self.assertTrue(set(diff) <= set(range(3, 11)))

    def test_fat32_backup_patch_and_mismatch(self):
        self.make_image(4096, 131072 * 512)
        raw = bytearray(512)
        raw[:3] = b'\xeb\x58\x90'
        raw[3:11] = b'MSDOS5.0'
        struct.pack_into('<H', raw, 11, 512)
        raw[13] = 1
        struct.pack_into('<H', raw, 14, 32)
        raw[16] = 2
        struct.pack_into('<I', raw, 32, 131072)
        struct.pack_into('<I', raw, 36, 1009)
        struct.pack_into('<I', raw, 44, 2)
        struct.pack_into('<H', raw, 48, 1)
        struct.pack_into('<H', raw, 50, 6)
        raw[82:90] = b'FAT32   '
        raw[510:] = b'\x55\xaa'
        sha = hashlib.sha256(raw).hexdigest()
        for valid_backup in (False, True):
            with self.subTest(valid_backup=valid_backup):
                with open(self.image, 'r+b') as f:
                    f.seek(self.start)
                    f.write(raw)
                    f.seek(self.start + 6 * 512)
                    f.write(raw if valid_backup else b'Q' * 512)
                rc, _, err = self.run_cli(['vbr', 'escribir', '--particion', '1', '--ocultos', '8', '--preimagen', sha], self.phrase('VBR', True))
                self.assertEqual(rc, 0 if valid_backup else 2, err)
                with open(self.image, 'rb') as f:
                    f.seek(self.start)
                    primary = f.read(512)
                    f.seek(self.start + 6 * 512)
                    backup = f.read(512)
                if valid_backup:
                    self.assertEqual(primary, backup)
                    self.assertEqual(struct.unpack_from('<I', primary, 28)[0], 8)
                    self.assertEqual(primary[:28] + primary[32:], raw[:28] + raw[32:])
                else:
                    self.assertEqual(primary, raw)
                self.assert_exterior()

    def test_dry_read_and_write_never_read_content(self):
        for action in ('leer', 'escribir'):
            opts = ['--perfil', 'win311', '--preimagen', self.sha] if action == 'escribir' else []
            with mock.patch.object(m, 'read_at', side_effect=AssertionError('read')), mock.patch.object(m, 'consent', side_effect=AssertionError('consent')):
                self.assertEqual(self.run_cli(['vbr', action, '--particion', '1', '--dry-run'] + opts)[0], 0)


if __name__ == '__main__':
    unittest.main()
