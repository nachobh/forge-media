"""Always-on injected file tests; no production safety bypasses."""
import errno
import os
import tempfile
import unittest
from unittest import mock

from extras_patron import medir, patron, recuperar


class FileAdapter:
    """Test-only faults in a private file (or explicitly owned integration loop)."""
    def __init__(self, path, kind='healthy', limit=16384, sector=512):
        self.path = str(path)
        self.kind = kind
        self.limit = limit
        self.sector = sector
        self.fd = os.open(self.path, os.O_RDWR)
        self.identity = self._identity()
        self.events = []
        self.max_request = 0

    def _identity(self):
        st = os.fstat(self.fd)
        return st.st_dev, st.st_ino, st.st_rdev

    def close(self):
        if self.fd >= 0:
            os.close(self.fd)
            self.fd = -1

    def read(self, offset, length):
        self.max_request = max(self.max_request, length)
        if self.kind == 'short_read':
            return b''
        data = bytearray()
        for p in range(offset, offset + length, self.sector):
            if self.kind == 'eio' and p // self.sector in (7, 23, 71):
                raise OSError(errno.EIO, 'test_io')
            physical = p % self.limit if self.kind == 'alias' else p
            data.extend(os.pread(self.fd, self.sector, physical))
        return bytes(data)

    def write(self, offset, data):
        self.events.append(('write', offset, len(data)))
        self.max_request = max(self.max_request, len(data))
        if self.kind == 'short_write':
            return len(data) - 1
        for i in range(0, len(data), self.sector):
            p = offset + i
            if self.kind == 'write_eio' and p // self.sector == 7:
                raise OSError(errno.EIO, 'test_io')
            if self.kind == 'discard' and p >= self.limit:
                continue
            if self.kind == 'holes' and p // self.sector in (7, 23, 71):
                continue
            physical = p % self.limit if self.kind == 'alias' else p
            if os.pwrite(self.fd, data[i:i + self.sector], physical) != self.sector:
                raise OSError(errno.EIO, 'test_short_io')
        return len(data)

    def fsync(self):
        self.events.append(('fsync',))
        os.fsync(self.fd)

    def cold_reopen(self):
        self.events.append(('cold_reopen',))
        if self.kind == 'warm':
            return False
        # Private regular-file cache is explicitly evicted, never host-wide.
        if not hasattr(os, 'posix_fadvise'):
            return False
        os.posix_fadvise(self.fd, 0, 0, os.POSIX_FADV_DONTNEED)
        identity = self.identity
        self.close()
        self.fd = os.open(self.path, os.O_RDWR)
        if self._identity() != identity:
            raise OSError('test_identity_changed')
        return True


class Capacidad(unittest.TestCase):
    SIZE = 65536

    def experiment(self, kind, size=None, limit=16384, sector=512):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, 'own.img')
            with open(path, 'wb') as stream:
                stream.truncate(size or self.SIZE)
            adapter = FileAdapter(path, kind, limit=limit, sector=sector)
            try:
                data = medir(adapter, size or self.SIZE, sector=sector,
                             block_bytes=8192, seed=b'a' * 16)
                self.assertLessEqual(adapter.max_request, 8192)
                if kind not in ('short_write', 'write_eio'):
                    first_sync = adapter.events.index(('fsync',))
                    writes = adapter.events[:first_sync]
                    self.assertEqual(sum(event[2] for event in writes), size or self.SIZE)
                    self.assertEqual(adapter.events[first_sync + 1], ('cold_reopen',))
                return data
            finally:
                adapter.close()

    def test_healthy(self):
        data = self.experiment('healthy')
        self.assertEqual(data, dict(schema=1, mode='medir', verdict='healthy',
                                   advertised_bytes=self.SIZE,
                                   verified_prefix_bytes=self.SIZE, mechanism=None, rc=0))

    def test_discard_sector_boundary(self):
        for limit in (512, 16896, 65024):
            with self.subTest(limit=limit):
                data = self.experiment('discard', limit=limit)
                self.assertEqual((data['rc'], data['mechanism'], data['verified_prefix_bytes']),
                                 (1, 'discard', limit))

    def test_alias_inferred_not_first_error(self):
        for limit in (512, 16384, 16896):
            with self.subTest(limit=limit):
                data = self.experiment('alias', limit=limit)
                self.assertEqual((data['rc'], data['mechanism'], data['verified_prefix_bytes']),
                                 (1, 'alias', limit))

    def test_4kn(self):
        for kind in ('healthy', 'discard', 'alias'):
            with self.subTest(kind=kind):
                data = self.experiment(kind, sector=4096)
                self.assertEqual(data['rc'], 0 if kind == 'healthy' else 1)

    def test_ambiguous_faults_never_offer_prefix(self):
        for kind in ('holes', 'eio', 'write_eio', 'short_read', 'short_write', 'warm'):
            with self.subTest(kind=kind):
                data = self.experiment(kind)
                self.assertEqual(data['rc'], 3)
                self.assertEqual(data['verdict'], 'inconclusive')
                self.assertEqual(data['verified_prefix_bytes'], 0)
                self.assertIsNone(data['mechanism'])

    def test_no_prefix(self):
        self.assertEqual(self.experiment('discard', limit=0)['rc'], 3)

    def test_invalid_geometry_no_io(self):
        adapter = mock.Mock()
        for kwargs in ({'advertised_bytes': 0}, {'advertised_bytes': 513},
                       {'advertised_bytes': 1024, 'sector': 0},
                       {'advertised_bytes': 1024, 'block_bytes': 2 ** 21},
                       {'advertised_bytes': 1024, 'seed': b''}):
            self.assertEqual(medir(adapter, **kwargs)['rc'], 2)
        self.assertEqual(adapter.mock_calls, [])

    def test_pattern_nonce_address_integrity(self):
        seed = b'x' * 16
        data = patron(seed, 17)
        self.assertEqual(recuperar(data, seed), 17)
        self.assertEqual(data, patron(seed, 17))
        self.assertNotEqual(data, patron(seed, 18))
        self.assertNotEqual(data, patron(b'y' * 16, 17))
        self.assertGreater(len(set(data[32:])), 100)
        self.assertIsNone(recuperar(data[:-1] + bytes([data[-1] ^ 1]), seed))
        self.assertIsNone(recuperar(data, b'y' * 16))

    def test_all_writes_before_first_read_and_fresh_seed(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, 'own.img')
            with open(path, 'wb') as stream:
                stream.truncate(self.SIZE)
            adapter = FileAdapter(path)
            original = adapter.read
            def guarded(offset, length):
                self.assertIn(('cold_reopen',), adapter.events)
                self.assertGreaterEqual(sum(e[2] for e in adapter.events if e[0] == 'write'), self.SIZE)
                return original(offset, length)
            try:
                with mock.patch.object(adapter, 'read', side_effect=guarded):
                    self.assertEqual(medir(adapter, self.SIZE, seed=b'a' * 16)['rc'], 0)
                self.assertIsNone(recuperar(os.pread(adapter.fd, 512, 0), b'a' * 16))
            finally:
                adapter.close()

    def test_revalidation_and_boundary_disagreement(self):
        # Fail after the initial full pass, not during classification: evidence
        # must be revoked rather than leaking a previously plausible prefix.
        for kind, fail_phase in (('healthy', 2), ('discard', 2),
                                 ('alias', 2), ('discard', 3), ('alias', 3),
                                 ('alias', 4)):
            with self.subTest(kind=kind, phase=fail_phase), tempfile.TemporaryDirectory() as td:
                path = os.path.join(td, 'own.img')
                with open(path, 'wb') as stream:
                    stream.truncate(self.SIZE)
                adapter = FileAdapter(path, kind)
                original = adapter.cold_reopen
                phase = [0]
                def corrupt():
                    status = original()
                    phase[0] += 1
                    if phase[0] == fail_phase:
                        os.pwrite(adapter.fd, b'\x00' * 512, 0)
                        os.fsync(adapter.fd)
                        original()
                    return status
                try:
                    with mock.patch.object(adapter, 'cold_reopen', side_effect=corrupt):
                        data = medir(adapter, self.SIZE, seed=b'a' * 16)
                    self.assertEqual(data['rc'], 3)
                    self.assertEqual(data['verified_prefix_bytes'], 0)
                    self.assertIsNone(data['mechanism'])
                finally:
                    adapter.close()

    def test_large_target_keeps_requests_bounded(self):
        size = 2 * 1024 * 1024
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, 'own.img')
            with open(path, 'wb') as stream:
                stream.truncate(size)
            adapter = FileAdapter(path)
            try:
                data = medir(adapter, size)
                self.assertEqual(data['rc'], 0)
                self.assertEqual(adapter.max_request, 1024 * 1024)
            finally:
                adapter.close()


if __name__ == '__main__':
    unittest.main()
