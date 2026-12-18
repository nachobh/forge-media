"""Private opt-in M3 bank. Never accepts an externally supplied device."""
import contextlib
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

import extras_comun as common
import extras_particiones as m
from extras_tablas import disenar_tabla

MIB = 1024 * 1024


def run(argv, input=None):
    p = subprocess.run(argv, input=input, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       universal_newlines=True, env=dict(os.environ, LC_ALL='C', PATH=common.PATH), timeout=240)
    if p.returncode:
        raise AssertionError((argv, p.returncode, p.stdout, p.stderr))
    return p


@contextlib.contextmanager
def own_loop(image):
    before = os.stat(str(image))
    loop = run(['losetup', '--find', '--show', '--partscan', str(image)]).stdout.strip()
    if not loop.startswith('/dev/loop') or not loop[9:].isdigit():
        raise AssertionError('unexpected loop name')
    def records():
        return json.loads(run(['losetup', '--json', '--list', '--output', 'NAME,BACK-FILE', loop]).stdout).get('loopdevices', [])
    def owned(rows):
        if not rows or not rows[0].get('back-file'):
            return False
        st = os.stat(rows[0]['back-file'])
        return (st.st_dev, st.st_ino) == (before.st_dev, before.st_ino)
    try:
        assert owned(records()), 'backing inode mismatch'
        children = []
        base = Path('/sys/class/block') / Path(loop).name
        for child in base.iterdir():
            if (child / 'partition').is_file():
                assert child.name.startswith(Path(loop).name + 'p')
                children.append('/dev/' + child.name)
        yield loop, sorted(children)
    finally:
        assert owned(records()), 'loop replaced; will not detach foreign backing'
        run(['losetup', '--detach', loop])
        for attempt in range(40):
            if not owned(records()):
                break
            time.sleep(0.1)
        else:
            raise AssertionError('own loop still attached')


class TTY(io.StringIO):
    def isatty(self):
        return True


def format_image(image, fmt, start, size):
    out, err = io.StringIO(), TTY()
    answer = 'FORMATEAR %s %d\nVACIO\n' % (image.name, image.stat().st_size)
    with mock.patch.object(sys, 'stdin', TTY(answer)), mock.patch.object(sys, 'stderr', err), contextlib.redirect_stdout(out):
        rc = m.main(['formatear', '--imagen', str(image), '--desde', str(start), '--bytes', str(size), '--formato', fmt, '--json'])
    assert rc == 0, (rc, out.getvalue(), err.getvalue())
    return json.loads(out.getvalue())


def worker(kind):
    with tempfile.TemporaryDirectory(prefix='forja-loop-m3-') as td:
        os.chmod(td, 0o700)
        root = Path(td)
        os.environ.update(HOME=td, XDG_CONFIG_HOME=str(root / 'config'))
        image = root / 'own.img'
        with image.open('wb') as f:
            f.truncate(64 * MIB if kind in ('dos', 'gpt', 'resize') else 256 * MIB)
        if kind in ('dos', 'gpt', 'formats', 'prefix'):
            label = 'gpt' if kind == 'gpt' else 'dos'
            script = 'label: %s\nunit: sectors\n\nstart=2048,size=65536,type=%s\n' % (label, 'linux' if label == 'gpt' else '83')
            if kind in ('formats', 'prefix'):
                script = 'label: dos\nunit: sectors\n\nstart=2048,size=262144,type=c\nstart=264192,size=131072,type=83\n'
            # sfdisk requires stdin, never an interactive command stream.
            run(['sfdisk', '--no-act', str(image)], script)
            run(['sfdisk', str(image)], script)
            with own_loop(image) as (loop, children):
                assert len(children) == (2 if kind in ('formats', 'prefix') else 1), children
                table = json.loads(run(['sfdisk', '--json', loop]).stdout)['partitiontable']
                assert table['label'] == label
                run(['sfdisk', '--verify', loop])
                for p, child in zip(table['partitions'], children):
                    assert int(run(['blockdev', '--getsize64', child]).stdout) == p['size'] * 512
                with open(loop, 'rb') as f:
                    assert not disenar_tabla(f, image.stat().st_size, 512)['errors']
                output, errors = io.StringIO(), TTY()
                phrase = 'DISENAR %s %d\n' % (Path(loop).name, image.stat().st_size)
                with mock.patch.object(sys, 'stdin', TTY(phrase)), mock.patch.object(sys, 'stderr', errors), contextlib.redirect_stdout(output):
                    rc = m.main(['disenar', '--dispositivo', loop, '--json'])
                assert rc == 0, (rc, output.getvalue(), errors.getvalue())
                exported = json.loads(output.getvalue())
                assert exported['table'] == label and exported['physical_sector'] >= exported['logical_sector']
            if kind in ('formats', 'prefix'):
                # Production deliberately rejects attached images; format after detach.
                with image.open('rb') as f:
                    prefix = f.read(MIB)
                report = format_image(image, 'fat32' if kind == 'formats' else 'ext4', MIB, 128 * MIB)
                assert report['verified']
                with image.open('rb') as f:
                    assert f.read(MIB) == prefix
                if kind == 'formats':
                    format_image(image, 'ext2', 129 * MIB, 64 * MIB)
                with own_loop(image) as (loop, children):
                    run(['sfdisk', '--verify', loop])
                    fs = run(['blkid', '-p', '-o', 'export', children[0]]).stdout
                    assert ('TYPE=vfat' if kind == 'formats' else 'TYPE=ext4') in fs
                    if kind == 'formats':
                        assert 'TYPE=ext2' in run(['blkid', '-p', '-o', 'export', children[1]]).stdout
        elif kind == 'resize':
            # Fixed start and unchanged boot gap; FS shrinks before partition,
            # partition grows before FS. UUID and boot bytes survive both phases.
            run(['sfdisk', str(image)], 'label: dos\n\nstart=2048,size=98304,type=83\n')
            format_image(image, 'ext4', MIB, 48 * MIB)
            with image.open('rb') as f:
                boot = f.read(MIB)
            with own_loop(image) as (loop, children):
                child = children[0]
                uuid = run(['blkid', '-s', 'UUID', '-o', 'value', child]).stdout
                run(['e2fsck', '-f', '-p', child])
                run(['resize2fs', child, '24M'])
                run(['e2fsck', '-f', '-n', child])
            run(['sfdisk', '-N', '1', str(image)], 'start=2048,size=49152,type=83\n')
            with own_loop(image) as (loop, children):
                assert int(run(['blockdev', '--getsize64', children[0]]).stdout) == 24 * MIB
                assert run(['blkid', '-s', 'UUID', '-o', 'value', children[0]]).stdout == uuid
            run(['sfdisk', '-N', '1', str(image)], 'start=2048,size=98304,type=83\n')
            with own_loop(image) as (loop, children):
                run(['e2fsck', '-f', '-p', children[0]])
                run(['resize2fs', children[0]])
                run(['e2fsck', '-f', '-n', children[0]])
                assert run(['blkid', '-s', 'UUID', '-o', 'value', children[0]]).stdout == uuid
            with image.open('rb') as f:
                current = f.read(MIB)
            # Only the MBR size field was temporarily changed, now restored.
            assert current == boot
        else:
            raise AssertionError(kind)


class LoopM3(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.geteuid() != 0:
            raise unittest.SkipTest('requires root and private mount namespace')
        for name in ('unshare', 'losetup', 'sfdisk', 'blockdev', 'blkid', 'mkfs.fat', 'fsck.fat', 'mkfs.ext2', 'mkfs.ext4', 'e2fsck', 'resize2fs'):
            if not common.disponible(name):
                raise unittest.SkipTest('requires ' + name)
        p = subprocess.run(['unshare', '--mount', '--propagation', 'private', 'true'], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if p.returncode:
            raise unittest.SkipTest('private mount namespace unavailable')

    def check_worker(self, kind):
        run(['unshare', '--mount', '--propagation', 'private', sys.executable, str(Path(__file__).resolve()), kind])


if __name__ == '__main__':
    worker(sys.argv[1])
