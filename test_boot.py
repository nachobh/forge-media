"""Synthetic boot tests: no real block node or host inventory is used."""
import argparse
import contextlib
import io
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest import mock

import extras_boot as boot
from fixtures_loop_m3 import TTY
from test_cli import env_base, run
from test_menu import run_menu


class BootTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.image = self.root / 'own.raw'
        self.size = 4 << 20
        first = bytearray(512)
        first[440:444] = b'SIGN'
        first[446] = 128
        first[450] = 0x83
        struct.pack_into('<II', first, 454, 2048, 4096)
        first[510:] = b'\x55\xaa'
        with self.image.open('wb') as f:
            f.write(first)
            f.truncate(self.size)
        self.argv = ['instalar', '--imagen', str(self.image), '--particion', '1', '--cargador', 'grub-bios']

    def invoke(self, *args, answer='', tty=True):
        input_ = TTY(answer) if tty else io.StringIO(answer)
        with mock.patch.object(sys, 'stdin', input_), mock.patch.object(sys, 'stderr', TTY()) as err, \
                contextlib.redirect_stdout(io.StringIO()) as out:
            rc = boot.main(self.argv + list(args))
        return rc, out.getvalue(), err.getvalue()

    def test_dry_run_no_image_open_or_host_inspection(self):
        with mock.patch.object(boot.os, 'open', side_effect=AssertionError), \
                mock.patch.object(boot, 'dependencies', side_effect=AssertionError):
            rc, out, err = self.invoke('--dry-run')
        self.assertEqual(rc, 0, err)
        self.assertIn('losetup --find --show --partscan', out)
        self.assertIn('--boot-directory', out)

    def test_missing_installer_package(self):
        with mock.patch.object(boot.common, 'disponible', side_effect=lambda n: None if n == 'grub-install' else n):
            rc, _, err = self.invoke()
        self.assertEqual(rc, 2)
        self.assertIn('grub2-common', err)

    def test_missing_syslinux_helpers(self):
        self.argv[-1] = 'syslinux'
        with mock.patch.object(boot.common, 'disponible', side_effect=lambda n: None if n == 'mcopy' else n):
            rc, _, err = self.invoke()
        self.assertEqual(rc, 2)
        self.assertIn('mtools', err)

    def test_image_only_no_symlink(self):
        alias = self.root / 'alias.raw'
        alias.symlink_to(self.image)
        self.argv[2] = str(alias)
        self.assertEqual(self.invoke('--dry-run')[0], 2)

    def test_exact_authorization_before_inventory_or_namespace(self):
        with mock.patch.object(boot, 'dependencies'), mock.patch.object(boot.os, 'geteuid', return_value=0), \
                mock.patch.object(boot, 'namespace', side_effect=AssertionError):
            for answer, tty in (('INSTALAR own.raw 4194304\nVACIO\n', False),
                                ('INSTALAR own.raw 4194304 \nVACIO\n', True),
                                ('INSTALAR own.raw 4194304\nSÍ\n', True)):
                self.assertEqual(self.invoke(answer=answer, tty=tty)[0], 2)

    def test_gpt_requires_bios_embedding_partition(self):
        args = argparse.Namespace(cargador='grub-dual', particion=1, esp=2, mbr=False)
        table = dict(table='gpt', errors=[], partitions=[dict(index=1, type='linux', start=2048, sectors=4096),
                                                        dict(index=2, type=boot.ESP, start=6144, sectors=65536)])
        with self.assertRaisesRegex(boot.common.Bloqueo, 'gpt_bios_boot_partition_required'):
            boot.geometry(args, table, 512)

    def test_module_bytes_and_package_versions_must_match(self):
        canonical = self.root / 'modules' / 'bios' / 'menu.c32'
        canonical.parent.mkdir(parents=True)
        mod = self.root / 'menu.c32'
        canonical.write_bytes(b'BIOS')
        mod.write_bytes(b'UEFI')
        args = argparse.Namespace(cargador='syslinux', modulo=[str(mod)], mbr=False)
        with mock.patch.object(boot, 'SYSLINUX', str(self.root)), mock.patch.object(boot, 'required'), \
                mock.patch.object(boot, 'command', return_value='installed 6.04+b1\ninstalled 6.04\n') as cmd:
            with self.assertRaisesRegex(boot.common.Bloqueo, 'incompatible_syslinux_module'):
                boot.modules(args)
            mod.write_bytes(b'BIOS')
            self.assertEqual(boot.modules(args), ({'menu.c32': b'BIOS'}, None))
            cmd.return_value = 'installed 6.04\ninstalled 6.03\n'
            with self.assertRaisesRegex(boot.common.Bloqueo, 'incompatible_syslinux_version'):
                boot.modules(args)

    def test_loader_commands_never_require_nvram_or_real_device(self):
        tools = {n: n for n in ('grub-install', 'syslinux', 'extlinux')}
        bios, efi = boot.installer('grub-dual', tools, 'owned-loop', 'owned-part', 'private-boot', 'private-esp')
        self.assertEqual(bios[-1], 'owned-loop')
        self.assertIn('--target=i386-pc', bios)
        self.assertIn('--target=x86_64-efi', efi)
        self.assertIn('--no-nvram', efi)
        self.assertIn('--removable', efi)
        self.assertEqual(list(boot.installer('syslinux', tools, '', 'owned-part', '')), [['syslinux', '--install', 'owned-part']])
        self.assertEqual(list(boot.installer('extlinux', tools, '', '', 'private-boot')), [['extlinux', '--install', 'private-boot']])

    def test_loop_finally_detaches_owned_only_and_does_not_detach_reused(self):
        fd = os.open(str(self.image), os.O_RDONLY)
        self.addCleanup(os.close, fd)
        st = os.fstat(fd)
        inode = (st.st_dev, st.st_ino)
        def read(name, binary=False):
            return os.fsencode(str(self.image)) if binary else ('512' if name.endswith('logical_block_size') else '8192')
        with mock.patch.object(boot, 'command', side_effect=['/dev/loop37\n', '']) as cmd, \
                mock.patch.object(boot, 'sysread', side_effect=read), mock.patch.object(boot, 'loop_inode', side_effect=[inode, inode, None]):
            with self.assertRaisesRegex(RuntimeError, 'inside'):
                with boot.own_loop('losetup', fd, str(self.image)):
                    raise RuntimeError('inside')
            self.assertEqual(cmd.call_args_list[-1][0][0], ['losetup', '--detach', '/dev/loop37'])
        with mock.patch.object(boot, 'command', return_value='/dev/loop37\n') as cmd, \
                mock.patch.object(boot, 'loop_inode', return_value=(0, 0)):
            with self.assertRaisesRegex(OSError, 'cleanup_unverified'):
                with boot.own_loop('losetup', fd, str(self.image)):
                    self.fail('unexpected loop accepted')
            self.assertEqual(cmd.call_count, 1)

    def test_staged_grub_install_does_not_commit_unexpected_changes(self):
        for corrupt in (True, False):
            before = self.image.read_bytes()
            tools = {n: n for n in ('grub-install', 'losetup', 'mount', 'umount', 'blkid')}
            active = []
            @contextlib.contextmanager
            def loop(tool, fd, path):
                self.assertNotEqual(path, str(self.image))
                active.append(fd)
                try:
                    yield 'OWN', 'NOT_SYSFS', lambda: None
                finally:
                    active.pop()
            def command(argv, size=0):
                if argv[0] == 'blkid':
                    return 'ext2\n'
                self.assertEqual(argv[-1], 'OWN')
                self.assertIn('--target=i386-pc', argv)
                root = Path(argv[2]) / 'grub' / 'i386-pc'
                root.mkdir(parents=True)
                (root / 'normal.mod').write_bytes(b'\x7fELFtest')
                (root / 'core.img').write_bytes(b'core')
                os.pwrite(active[0], b'loader', 0)
                if corrupt:
                    os.pwrite(active[0], b'wrong', 440)
                return ''
            with mock.patch.object(boot, 'dependencies', return_value=tools), mock.patch.object(boot.os, 'geteuid', return_value=0), \
                    mock.patch.object(boot, 'namespace'), mock.patch.object(boot.images, 'unattached'), \
                    mock.patch.object(boot, 'own_loop', loop), mock.patch.object(boot, 'child_node', return_value='OWN_PART'), \
                    mock.patch.object(boot, 'mounted', side_effect=lambda *a, **k: contextlib.ExitStack()), \
                    mock.patch.object(boot, 'mountpoint', side_effect=tempfile.TemporaryDirectory), \
                    mock.patch.object(boot, 'command', side_effect=command):
                rc, out, err = self.invoke('--json', answer='INSTALAR own.raw 4194304\nVACIO\n')
            if corrupt:
                self.assertEqual(rc, 3, err)
                self.assertEqual(self.image.read_bytes(), before)
            else:
                self.assertEqual(rc, 0, err)
                self.assertIn('"verified": true', out)
                self.assertEqual(self.image.read_bytes()[440:], before[440:])

    def test_cli_and_guided_menu_english_dry_runs(self):
        env = env_base(str(self.root), FORGE_LANG='en')
        menu = self.root / 'syslinux.cfg'
        menu.write_text('LABEL a\nKERNEL /vmlinuz\n')
        calls = (('5\n1\n%s\n1\ngrub-bios\n' % self.image, 'instalar'),
                 ('5\n2\n%s\n' % menu, 'menus'),
                 ('6\n1\n%s\n' % self.image, 'iso'))
        for keys, mode in calls:
            with self.subTest(mode=mode):
                result = run_menu(keys + '0\n0\n', env, args=('--dry-run',))
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('CLI: ./forge_media.sh --tipo ' + mode, result.stdout)
                self.assertIn('Exit', result.stdout)
        parsed = run(['--tipo', 'menus', '--archivo', str(menu), '--listar', '--json'], env)
        self.assertIn('"kernel": "/vmlinuz"', parsed.stdout)
