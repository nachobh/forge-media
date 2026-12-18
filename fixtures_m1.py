"""Synthetic, sparse 64 MiB fixtures. No host block inventory."""
import contextlib
import io
import json
import os
from pathlib import Path
import struct
import tempfile
import unittest
import zlib
from unittest import mock

SIZE = 64 * 1024 * 1024


def sparse(path, size=SIZE):
    with open(path, 'wb') as f:
        f.truncate(size)
    return path


def dos(path, sector=512, extended=False):
    sparse(path)
    b = bytearray(512)
    b[510:] = b'\x55\xaa'
    b[450] = 15 if extended else 12
    struct.pack_into('<II', b, 454, 2048, 65536)
    with open(path, 'r+b') as f:
        f.write(b)
        if extended:
            e = bytearray(512)
            e[450] = 12
            struct.pack_into('<II', e, 454, 63, 4096)
            e[510:] = b'\x55\xaa'
            f.seek(2048 * sector)
            f.write(e)
    return path


def gpt(path, sector=512):
    sparse(path)
    sectors = SIZE // sector
    entries = bytearray(128 * 128)
    entries[:16] = b'\x01' * 16
    entries[16:32] = b'\x02' * 16
    struct.pack_into('<QQ', entries, 32, 2048, 4095)
    span = len(entries) // sector
    def header(lba, alternate, entry_lba):
        h = bytearray(sector)
        h[:8] = b'EFI PART'
        struct.pack_into('<IIIIQQQQ', h, 8, 0x10000, 92, 0, 0, lba, alternate, 2 + span, sectors - span - 2)
        h[56:72] = b'\x03' * 16
        struct.pack_into('<QIII', h, 72, entry_lba, 128, 128, zlib.crc32(entries) & 0xffffffff)
        struct.pack_into('<I', h, 16, zlib.crc32(h[:92]) & 0xffffffff)
        return h
    with open(path, 'r+b') as f:
        m = bytearray(512)
        m[450] = 0xee
        struct.pack_into('<II', m, 454, 1, sectors - 1)
        m[510:] = b'\x55\xaa'
        f.write(m)
        f.seek(sector)
        f.write(header(1, sectors - 1, 2))
        f.seek(2 * sector)
        f.write(entries)
        f.seek((sectors - span - 1) * sector)
        f.write(entries)
        f.seek((sectors - 1) * sector)
        f.write(header(sectors - 1, 1, sectors - span - 1))
    return path


def fat(path, divergent=False):
    sparse(path)
    boot = bytearray(512)
    boot[:3] = b'\xeb\x58\x90'
    boot[3:11] = b'MSDOS5.0'
    struct.pack_into('<HBHB', boot, 11, 512, 8, 32, 2)
    struct.pack_into('<I', boot, 28, 8192)
    struct.pack_into('<II', boot, 32, SIZE // 512, 128)
    struct.pack_into('<IHH', boot, 44, 2, 1, 6)
    boot[82:90] = b'FAT32   '
    boot[510:] = b'\x55\xaa'
    info = bytearray(512)
    info[:4], info[484:488], info[508:] = b'RRaA', b'rrAa', b'\0\0\x55\xaa'
    table = bytearray(128 * 512)
    struct.pack_into('<IIIII', table, 0, 0x0ffffff8, 0xffffffff, 0x0fffffff, 0x0fffffff, 0x0fffffff)
    def entry(name, attr, cluster, length=0):
        e = bytearray(32)
        e[:11] = name
        e[11] = attr
        struct.pack_into('<H', e, 26, cluster)
        struct.pack_into('<I', e, 28, length)
        return e
    data_offset = (32 + 256) * 512
    payload = b'Synthetic DWIN configuration\n'
    with open(path, 'r+b') as f:
        for sector, b in ((0, boot), (6, boot), (1, info), (7, info)):
            f.seek(sector * 512)
            f.write(b)
        f.seek(32 * 512)
        f.write(table)
        if divergent:
            table[12] ^= 1
        f.seek(160 * 512)
        f.write(table)
        f.seek(data_offset)
        f.write(entry(b'DWIN_SET   ', 16, 3))
        f.seek(data_offset + 4096)
        f.write(entry(b'CONFIG  CFG', 32, 4, len(payload)))
        f.seek(data_offset + 8192)
        f.write(payload)
    return payload


class Banco(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.image = self.root / 'source.img'
        sparse(self.image)
        self.env = mock.patch.dict(os.environ, {'HOME': str(self.root), 'XDG_CONFIG_HOME': str(self.root / 'config'), 'FORJA_LANG': 'es'})
        self.env.start()
        self.addCleanup(self.env.stop)

    def call(self, module, mode, *options):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = module.main([mode, '--imagen', str(self.image), '--json'] + list(options))
        return rc, out.getvalue(), err.getvalue()

    def data(self, module, mode, *options):
        rc, out, err = self.call(module, mode, *options)
        return rc, json.loads(out), err
