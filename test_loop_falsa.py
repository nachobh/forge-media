"""Opt-in destructive experiments ONLY on newly allocated private 64 MiB loops."""
import contextlib
import fcntl
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from extras_patron import medir
from test_capacidad import FileAdapter

SIZE = 64 * 1024 * 1024
LIMIT = 16 * 1024 * 1024
PATH = '/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin'


def run(argv):
    return subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          universal_newlines=True,
                          env=dict(os.environ, LC_ALL='C', PATH=PATH), timeout=180)


def records(loop):
    r = run(['losetup', '--json', '--list', '--output', 'NAME,BACK-FILE', loop])
    if r.returncode:
        raise AssertionError('loop_lookup:' + r.stderr)
    return json.loads(r.stdout or '{}').get('loopdevices', [])


def owns(loop, identity):
    entries = records(loop)
    if not entries or not entries[0].get('back-file'):
        return False
    try:
        st = os.stat(entries[0]['back-file'])
    except FileNotFoundError:
        return False
    return (st.st_dev, st.st_ino) == identity


class LoopAdapter(FileAdapter):
    def __init__(self, path, kind, limit, backing_identity):
        super().__init__(path, kind, limit)
        self.backing_identity = backing_identity

    def cold_reopen(self):
        # Linux BLKFLSBUF on our exclusive, newly created, unmounted loop only.
        if not owns(self.path, self.backing_identity):
            raise OSError('loop_identity_changed')
        fcntl.ioctl(self.fd, 0x1261)
        identity = self.identity
        self.close()
        self.fd = os.open(self.path, os.O_RDWR | os.O_EXCL)
        if self._identity() != identity or not owns(self.path, self.backing_identity):
            raise OSError('loop_identity_changed')
        return True


def worker(kind):
    # The worker is launched only below, inside unshare --mount --propagation private.
    assert os.geteuid() == 0
    assert os.stat('/proc/self/ns/mnt').st_ino != os.stat('/proc/1/ns/mnt').st_ino
    with tempfile.TemporaryDirectory() as td:
        image = Path(td) / 'own-new.img'
        with image.open('xb') as stream:
            stream.truncate(SIZE)
        st = image.stat()
        identity = st.st_dev, st.st_ino
        loop = None
        adapter = None
        try:
            r = run(['losetup', '--find', '--show', '--partscan', str(image)])
            assert r.returncode == 0, r.stderr
            loop = r.stdout.strip()
            assert loop.startswith('/dev/loop') and loop[9:].isdigit()
            assert owns(loop, identity)
            # Empty fresh image: no partition nodes should exist; no host inventory.
            sysfs = Path('/sys/class/block') / Path(loop).name
            children = [p for p in sysfs.iterdir() if (p / 'partition').is_file()]
            assert not children
            if kind == 'volume':
                mountpoint = Path(td) / 'mounted'
                mountpoint.mkdir()
                os.chmod(td, 0o755)
                r = run(['mkfs.ext4', '-q', '-F', loop])
                assert r.returncode == 0, r.stderr
                r = run(['mount', '-o', 'nosuid,nodev,noexec', loop, str(mountpoint)])
                assert r.returncode == 0, r.stderr
                try:
                    uid = Path(__file__).stat().st_uid
                    assert uid != 0, 'unprivileged test owner required'
                    os.chown(str(mountpoint), uid, uid)
                    def drop():
                        os.setgroups([])
                        os.setgid(uid)
                        os.setuid(uid)
                    r = subprocess.run([sys.executable, str(Path(__file__).resolve()), '--volume', str(mountpoint)],
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                       universal_newlines=True, timeout=180, preexec_fn=drop,
                                       env=dict(os.environ, FORJA_LANG='en'))
                    assert r.returncode == 0, r.stdout + r.stderr
                    print(r.stdout)
                finally:
                    r = run(['umount', str(mountpoint)])
                    assert r.returncode == 0, r.stderr
                return
            if kind == 'exception':
                raise LookupError('teardown_fixture')
            if kind == 'f3probe':
                import extras_capacidad as cap
                import extras_comun as common
                from test_f3 import TTY
                binary = f3_binary()
                assert binary
                output = io.StringIO()
                errors = TTY()
                phrase = 'MEDIR %s %d\nVACIO\n' % (Path(loop).name, SIZE)
                with mock.patch.object(common, 'disponible', return_value=binary), mock.patch.object(sys, 'stdin', TTY(phrase)), mock.patch.object(sys, 'stderr', errors), contextlib.redirect_stdout(output):
                    rc = cap.main(['medir', '--dispositivo', loop, '--json'])
                assert rc == 0, (rc, output.getvalue(), errors.getvalue())
                data = json.loads(output.getvalue())
                assert data['verified_prefix_bytes'] == SIZE, data
                assert data['method'] == 'f3probe+pattern', data
                from extras_capacidad import calcular_recorte
                assert calcular_recorte(data)['safe_end_bytes'] == SIZE - 1024 * 1024
                print(json.dumps(data, sort_keys=True))
                return
            adapter = LoopAdapter(loop, kind, LIMIT, identity)
            # Replace initial descriptor with an exclusive block open as well.
            adapter.close()
            adapter.fd = os.open(loop, os.O_RDWR | os.O_EXCL)
            data = medir(adapter, SIZE)
            expected = 0 if kind == 'healthy' else 3 if kind == 'eio' else 1
            assert data['rc'] == expected, data
            assert data['verified_prefix_bytes'] == (SIZE if kind == 'healthy' else 0 if kind == 'eio' else LIMIT), data
            if kind in ('discard', 'alias'):
                assert data['mechanism'] == kind, data
                from extras_capacidad import calcular_recorte
                plan = calcular_recorte(data, margen_mib=1, tabla='mbr', sector=512)
                assert isinstance(plan, dict), plan
                assert plan['safe_end_bytes'] == LIMIT - 1024 * 1024, plan
                assert 0 < plan['safe_end_bytes'] < data['verified_prefix_bytes'], plan
            print(json.dumps(data, sort_keys=True))
        except LookupError:
            assert kind == 'exception'
        finally:
            if adapter is not None:
                adapter.close()
            if loop is not None:
                # Never detach a slot that has been reassigned to another backing.
                assert owns(loop, identity), 'lost_owned_loop'
                r = run(['losetup', '--detach', loop])
                assert r.returncode == 0, r.stderr
                for attempt in range(30):
                    if not owns(loop, identity):
                        break
                    time.sleep(0.1)
                else:
                    raise AssertionError('owned_loop_still_associated')


def volume_worker(path):
    import extras_capacidad as cap
    import extras_comun as common
    from test_f3 import TTY
    directory = os.environ.get('FORJA_F3_TEST_DIR') or PATH
    fs = os.statvfs(path)
    size = fs.f_blocks * fs.f_frsize
    output = io.StringIO()
    errors = TTY()
    with mock.patch.object(common, 'disponible', side_effect=lambda n: shutil.which(n, path=directory)), mock.patch.object(sys, 'stdin', TTY('MEDIR %s %d\nVACIO\n' % (Path(path).name, size))), mock.patch.object(sys, 'stderr', errors), contextlib.redirect_stdout(output):
        rc = cap.main(['medir', '--volumen', path, '--json'])
    assert rc == 0, (rc, output.getvalue(), errors.getvalue())
    data = json.loads(output.getvalue())
    assert data['scope'] == 'free_space' and data['verified_prefix_bytes'] == 0
    assert data['tested_bytes'] > 0 and Path(data['work_dir']).is_dir()
    assert 'Only free space is verified' in errors.getvalue(), errors.getvalue()
    print(output.getvalue())


def f3_binary():
    # Test-only selection permits an extracted package without installing it.
    directory = os.environ.get('FORJA_F3_TEST_DIR')
    return shutil.which('f3probe', path=directory or PATH)


@unittest.skipUnless(os.environ.get('FORJA_LOOP') == '1', 'requires FORJA_LOOP=1')
class LoopFalsa(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.geteuid() != 0:
            raise unittest.SkipTest('requires root for private mount namespace')
        if not all(shutil.which(x, path=PATH) for x in ('unshare', 'losetup')):
            raise unittest.SkipTest('requires util-linux')
        r = run(['unshare', '--mount', '--propagation', 'private', 'true'])
        if r.returncode:
            raise unittest.SkipTest('private mount namespace unavailable: ' + r.stderr.strip())

    def check_worker(self, kind):
        r = run(['unshare', '--mount', '--propagation', 'private', sys.executable,
                 str(Path(__file__).resolve()), '--worker', kind])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    @unittest.skipUnless(f3_binary(), 'requires real f3probe')
    def test_f3probe_real_y_prefijo(self):
        self.check_worker('f3probe')

    @unittest.skipUnless(all(shutil.which(n, path=os.environ.get('FORJA_F3_TEST_DIR') or PATH) for n in ('f3write', 'f3read')) and all(shutil.which(n, path=PATH) for n in ('mkfs.ext4', 'mount', 'umount')), 'requires real F3 and e2fsprogs/util-linux')
    def test_f3_volume_real_unprivileged_en(self):
        self.check_worker('volume')

    def test_sano_64mib(self):
        self.check_worker('healthy')

    def test_descarte_16mib_y_recorte(self):
        self.check_worker('discard')

    def test_alias_16mib_y_recorte(self):
        self.check_worker('alias')

    def test_eio_irregular(self):
        self.check_worker('eio')

    def test_teardown_incluso_excepcion(self):
        self.check_worker('exception')


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--worker':
        worker(sys.argv[2])
    elif len(sys.argv) == 3 and sys.argv[1] == '--volume':
        volume_worker(sys.argv[2])
    else:
        unittest.main()
