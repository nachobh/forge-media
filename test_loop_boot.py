"""Opt-in loaders on disposable images; no device path accepted as input."""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import extras_boot as boot
from fixtures_loop_m3 import MIB, TTY, own_loop, run


def executable(name):
    if name in ('syslinux', 'extlinux', 'mcopy', 'mattrib'):
        fixture = os.environ.get('FORGE_BOOT_TEST_DIR')
        if fixture:
            path = Path(fixture) / 'usr/bin' / name
            if path.is_file() and os.access(str(path), os.X_OK):
                return str(path)
    return find(name)


find = boot.common.disponible


def nvram():
    return {p.name: p.read_bytes() for p in Path('/sys/firmware/efi/efivars').glob('Boot*')}


def worker(loader):
    with tempfile.TemporaryDirectory(prefix='forja-loop-boot-') as td:
        os.environ.update(HOME=td, XDG_CONFIG_HOME=td)
        root = Path(td)
        image = root / 'own.raw'
        target = root / 'check'
        target.mkdir()
        dual = loader == 'grub-dual'
        with image.open('xb') as f:
            f.truncate((128 if dual else 64) * MIB)
        if dual:
            script = ('label: gpt\nunit: sectors\n\nstart=2048,size=4096,type=' + boot.BIOS_BOOT + '\n'
                      'start=6144,size=131072,type=' + boot.ESP + '\nstart=137216,size=98304,type=linux\n')
            index = 3
        else:
            script = 'label: dos\nunit: sectors\n\nstart=2048,size=98304,type=%s,bootable\n' % ('c' if loader == 'syslinux' else '83')
            index = 1
        run(['sfdisk', str(image)], script)
        with own_loop(image) as (_, children):
            assert len(children) == (3 if dual else 1), children
            if dual:
                run(['mkfs.fat', '-F', '32', '-h', '6144', children[1]])
            if loader == 'syslinux':
                run(['mkfs.fat', '-F', '32', '-h', '2048', children[0]])
            else:
                run(['mkfs.ext2', children[index - 1]])
        original = image.stat()
        baseline_nvram = nvram()
        out, err = io.StringIO(), TTY()
        consent = TTY('INSTALAR %s %d\nVACIO\n' % (image.name, original.st_size))
        args = ['instalar', '--imagen', str(image), '--particion', str(index), '--cargador', loader, '--json']
        if dual:
            args += ['--esp', '2']
        tool_path = boot.common.PATH
        if os.environ.get('FORGE_BOOT_TEST_DIR'):
            tool_path = os.path.join(os.environ['FORGE_BOOT_TEST_DIR'], 'usr/bin') + ':' + tool_path
        with mock.patch.object(boot.common, 'PATH', tool_path), mock.patch.object(boot.common, 'disponible', executable), \
                mock.patch.object(sys, 'stdin', consent), mock.patch.object(sys, 'stderr', err), contextlib.redirect_stdout(out):
            rc = boot.main(args)
        assert rc == 0, (rc, out.getvalue(), err.getvalue())
        assert nvram() == baseline_nvram
        report = json.loads(out.getvalue())
        assert report['verified'] and report['loader'] == loader
        boot.images.unattached(str(image), boot.images.signature(original))
        with image.open('rb') as f:
            assert any(f.read(440)) == loader.startswith('grub')
        with own_loop(image) as (_, children):
            for i, wanted in ((index - 1, [p for p in report['files'] if not p.startswith('ESP:')]),
                              (1, [p[4:] for p in report['files'] if p.startswith('ESP:')])):
                if not wanted:
                    continue
                run(['mount', '-o', 'ro,nosuid,nodev,noexec', children[i], str(target)])
                try:
                    for name in wanted:
                        assert (target / name).stat().st_size > 0, name
                finally:
                    run(['umount', str(target)])
        boot.images.unattached(str(image), boot.images.signature(original))


@unittest.skipUnless(os.environ.get('FORGE_LOOP') == '1', 'requires FORGE_LOOP=1')
class LoopBoot(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.geteuid() != 0:
            raise unittest.SkipTest('requires root and a private mount namespace')
        for name in ('unshare', 'losetup', 'sfdisk', 'mount', 'umount', 'blkid'):
            if not find(name):
                raise unittest.SkipTest('requires ' + name)
        if not Path('/dev/loop-control').exists():
            raise unittest.SkipTest('requires loop-control')
        p = subprocess.run(['unshare', '--mount', '--propagation', 'private', 'true'], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if p.returncode:
            raise unittest.SkipTest('private mount namespace unavailable')

    def verify(self, loader, tools, targets=()):
        for tool in tools:
            if not executable(tool):
                self.skipTest('requires ' + tool)
        for target in targets:
            if not (Path(boot.GRUB) / target / 'normal.mod').is_file():
                self.skipTest('requires GRUB modules for ' + target)
        run(['unshare', '--mount', '--propagation', 'private', sys.executable,
             str(Path(__file__).resolve()), loader])

    def test_bios(self):
        self.verify('grub-bios', ('grub-install', 'mkfs.ext2'), ('i386-pc',))

    def test_gpt_dual(self):
        self.verify('grub-dual', ('grub-install', 'mkfs.ext2', 'mkfs.fat'), ('i386-pc', 'x86_64-efi'))

    def test_syslinux_fat(self):
        self.verify('syslinux', ('syslinux', 'mkfs.fat', 'mcopy', 'mattrib'))

    def test_extlinux_ext2(self):
        self.verify('extlinux', ('extlinux', 'mkfs.ext2'))


if __name__ == '__main__':
    worker(sys.argv[1])
