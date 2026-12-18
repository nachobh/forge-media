"""Opt-in integration: only a newly-created loop in a private mount namespace."""
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from fixtures_m1 import dos, fat, SIZE
import extras_comun as common
import extras_rescate as rescue


def run(argv):
    return subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          universal_newlines=True, env=dict(os.environ, LC_ALL='C'), timeout=180)


class TTY(io.StringIO):
    def isatty(self):
        return True


def worker(kind):
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        image = root / 'own-new.img'
        if kind == 'fat':
            fat(image)
        else:
            dos(image)
        source_stat = image.stat()
        loop = None
        try:
            r = run(['losetup', '--find', '--show', '--partscan', '--read-only', str(image)])
            if r.returncode != 0:
                raise RuntimeError(r.stderr)
            loop = r.stdout.strip()
            if not loop.startswith('/dev/loop') or not loop[9:].isdigit():
                raise AssertionError('not an owned loop: ' + loop)
            # Targeted lookup, never enumerate all host loops or disks.
            r = run(['losetup', '--json', '--list', '--output', 'NAME,BACK-FILE', loop])
            record = json.loads(r.stdout)['loopdevices'][0]
            backing = os.stat(record['back-file'])
            assert (backing.st_dev, backing.st_ino) == (source_stat.st_dev, source_stat.st_ino)
            sysfs = Path('/sys/class/block') / Path(loop).name
            allowlist = {loop}
            for child in sysfs.iterdir():
                if (child / 'partition').is_file():
                    assert child.name.startswith(Path(loop).name + 'p')
                    allowlist.add('/dev/' + child.name)
            assert all(p.startswith(loop) for p in allowlist)
            if kind == 'exception':
                raise LookupError('teardown fixture')
            mode = 'fat32' if kind == 'fat' else 'clonar'
            args = [mode, '--dispositivo', loop, '--json']
            if mode == 'clonar':
                args += ['--salida', str(root / 'clone.img'), '--mapa', str(root / 'clone.map')]
            else:
                args += ['--salida', str(root / 'files')]
            answer = '%s %s %d\n' % (mode.upper(), Path(loop).name, SIZE)
            output = io.StringIO()
            errors = TTY()
            snapshots = []
            identify = common.identidad
            def trace_identity(st):
                value = identify(st)
                snapshots.append(value)
                return value
            with mock.patch.object(common, 'identidad', side_effect=trace_identity), mock.patch.object(sys, 'stdin', TTY(answer)), mock.patch.object(sys, 'stderr', errors), contextlib.redirect_stdout(output):
                rc = rescue.main(args)
            assert rc == 0, (rc, output.getvalue(), errors.getvalue(), snapshots)
            data = json.loads(output.getvalue())
            if mode == 'clonar':
                assert data['matches'] and data['complete']
                assert rescue.mapa_completo(root / 'clone.map', SIZE)
            else:
                assert (root / 'files/DWIN_SET/CONFIG.CFG').is_file()
                # No repairs: entire source must be byte-identical.
                with image.open('rb') as f, open(loop, 'rb') as block:
                    assert rescue.sha(f, SIZE) == rescue.sha(block, SIZE)
        except LookupError:
            assert kind == 'exception'
        finally:
            if loop is not None:
                r = run(['losetup', '--detach', loop])
                if r.returncode:
                    raise RuntimeError('detach:' + r.stderr)
                # LOOP_CLR_FD may be deferred while udev still holds a ref.
                import time
                for attempt in range(30):
                    r = run(['losetup', '--json', '--list', '--output', 'NAME,BACK-FILE', loop])
                    records = json.loads(r.stdout or '{}').get('loopdevices', [])
                    if not records or not records[0].get('back-file'):
                        break
                    try:
                        st = os.stat(records[0]['back-file'])
                    except OSError:
                        break
                    if (st.st_dev, st.st_ino) != (source_stat.st_dev, source_stat.st_ino):
                        break  # Slot reused; it is no longer ours. Never detach it.
                    time.sleep(0.1)
                else:
                    raise AssertionError('owned loop still associated')


@unittest.skipUnless(os.environ.get('FORGE_LOOP') == '1', 'requires FORGE_LOOP=1')
class LoopRescate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.geteuid() != 0:
            raise unittest.SkipTest('requires root for private mount namespace')
        if not all(shutil.which(x, path=common.PATH) for x in ('unshare', 'losetup', 'ddrescue', 'ddrescuelog')):
            raise unittest.SkipTest('requires util-linux and gddrescue')
        r = run(['unshare', '--mount', '--propagation', 'private', 'true'])
        if r.returncode:
            raise unittest.SkipTest('private mount namespace unavailable: ' + r.stderr.strip())

    def check_worker(self, kind):
        r = run(['unshare', '--mount', '--propagation', 'private', sys.executable,
                 str(Path(__file__).resolve()), '--worker', kind])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_clon_hash_y_mapa(self):
        self.check_worker('clone')

    @unittest.skipUnless(shutil.which('mcopy', path=common.PATH), 'requires mtools')
    def test_fat_extraccion_y_diff_cero(self):
        self.check_worker('fat')

    def test_teardown_incluso_excepcion(self):
        self.check_worker('exception')


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--worker':
        worker(sys.argv[2])
    else:
        unittest.main()
