"""M4 menu tests: temporary configs and synthetic tables, no host inventory."""
import contextlib
import io
import json
import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest import mock

import extras_menus as menus
from fixtures_m1 import gpt


GRUB = (b"# keep\nset timeout=3\nmenuentry 'Old' --class linux --id stable { # keep title comment\n"
        b"    set root='hd0,msdos1'\n    linux /old quiet # keep kernel comment\n"
        b"    initrd /keep.img\n}\n\nmenuentry 'Other' {\n    chainloader +1\n}\n")
SYS = (b'# keep\r\nDEFAULT stable\r\nLABEL stable\r\n    KERNEL /old\r\n'
       b'    APPEND quiet\r\n    INITRD /keep.img\r\n# tail')
CHECKER = menus.common.disponible('grub-script-check') or menus.common.disponible('grub2-script-check')


class TTY(io.StringIO):
    def isatty(self):
        return True


class MenuTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = mock.patch.dict(os.environ, {'HOME': tmp.name, 'XDG_CONFIG_HOME': tmp.name,
                                          'XDG_STATE_HOME': tmp.name, 'FORGE_LANG': 'es'})
        env.start()
        self.addCleanup(env.stop)

    def config(self, name, data):
        path = self.root / name
        path.write_bytes(data)
        return path

    def call(self, cfg, *argv, inputs=None):
        stdout, stderr = io.StringIO(), TTY() if inputs is not None else io.StringIO()
        stream = TTY(inputs or '') if inputs is not None else io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr), mock.patch('sys.stdin', stream):
            try:
                rc = menus.main(['menus', '--archivo', str(cfg), '--json'] + list(argv))
            except SystemExit as exc:
                rc = exc.code
        return rc, json.loads(stdout.getvalue()) if stdout.getvalue() else None, stderr.getvalue()

    def edit(self, cfg, *argv, inputs=None):
        return self.call(cfg, '--id', 'stable', '--etiqueta', 'Nuevo menú', '--kernel', '/new', *argv, inputs=inputs)

    def consent(self, cfg):
        return 'MENUS %s %d\nRESPALDO\n' % (cfg.name, cfg.stat().st_size)

    def no_temp(self):
        self.assertEqual(list(self.root.glob('.forja-menus-*')), [])

    def test_list_grub_and_syslinux(self):
        grub = self.config('grub.cfg', GRUB)
        syslinux = self.config('extlinux.conf', SYS)
        with mock.patch.object(menus.common, 'disponible', return_value=None):
            rc, out, err = self.call(grub, '--listar')
        self.assertEqual(rc, 0, err)
        self.assertEqual(out['entries'], [{'id': 'stable', 'label': 'Old', 'kernel': '/old'},
                                          {'id': None, 'label': 'Other', 'kernel': None}])
        rc, out, err = self.call(syslinux, '--listar')
        self.assertEqual(rc, 0, err)
        self.assertEqual(out['entries'], [{'id': 'stable', 'label': 'stable', 'kernel': '/old'}])
        self.assertEqual(out['format'], 'extlinux')
        self.no_temp()

    def test_grub_updates_by_id_without_rewriting_unmanaged_text(self):
        cfg = self.config('grub.cfg', GRUB)
        cfg.chmod(0o640)
        with mock.patch.object(menus.common, 'disponible', return_value='/grub-script-check'), \
                mock.patch.object(menus, 'grub_check') as check:
            rc, out, err = self.edit(cfg, '--append', 'quiet ro', inputs=self.consent(cfg))
            self.assertEqual(rc, 0, err)
            result = GRUB.replace(b"'Old'", b'"Nuevo men\xc3\xba"').replace(b'/old quiet', b'/new quiet ro')
            self.assertEqual(cfg.read_bytes(), result)
            self.assertEqual(check.call_args_list, [mock.call('/grub-script-check', GRUB),
                                                    mock.call('/grub-script-check', result)])
            self.assertEqual(Path(out['backup']).read_bytes(), GRUB)
            self.assertEqual(cfg.stat().st_mode & 0o777, 0o640)
            self.assertIn('+    linux /new quiet ro # keep kernel comment', out['diff'])
            inode = cfg.stat().st_ino
            rc, out, err = self.edit(cfg, '--append', 'quiet ro')
        self.assertEqual(rc, 0, err)
        self.assertFalse(out['changed'])
        self.assertIsNone(out['backup'])
        self.assertEqual(cfg.stat().st_ino, inode)
        self.assertEqual(len(list(self.root.glob('*.bak'))), 1)

    @unittest.skipUnless(CHECKER, 'grub-script-check not available')
    def test_real_grub_checker_with_candidate_on_stdin(self):
        cfg = self.config('grub.cfg', GRUB)
        rc, out, err = self.edit(cfg, '--append', 'root=PARTUUID=deadbeef-01', '--initrd', '/new.img', '--dry-run')
        self.assertEqual(rc, 0, err)
        self.assertIn('+    initrd /new.img', out['diff'])
        self.assertEqual(cfg.read_bytes(), GRUB)
        self.no_temp()

    def test_syslinux_updates_idempotently_preserving_crlf_and_omitted_fields(self):
        cfg = self.config('syslinux.cfg', SYS)
        rc, out, err = self.edit(cfg, inputs=self.consent(cfg))
        self.assertEqual(rc, 0, err)
        new = SYS.replace(b'    KERNEL /old', '    MENU LABEL Nuevo menú\r\n    KERNEL /new'.encode('utf-8'))
        self.assertEqual(cfg.read_bytes(), new)
        self.assertEqual(Path(out['backup']).read_bytes(), SYS)
        rc, out, err = self.edit(cfg)
        self.assertEqual(rc, 0, err)
        self.assertFalse(out['changed'])
        self.assertEqual(out['entries'][0]['id'], 'stable')
        self.assertEqual(cfg.read_bytes(), new)

    def test_syslinux_new_entry_and_explicit_optional_fields(self):
        cfg = self.config('boot.conf', b'# unmanaged (no final newline)')
        rc, out, err = self.edit(cfg, '--formato', 'extlinux', '--append', '', '--initrd', 'initrd.img',
                                 inputs=self.consent(cfg))
        self.assertEqual(rc, 0, err)
        self.assertEqual(cfg.read_bytes(), b'# unmanaged (no final newline)\nLABEL stable\n'
                         b'    MENU LABEL Nuevo men\xc3\xba\n    KERNEL /new\n    APPEND -\n    INITRD initrd.img\n')
        self.assertIn('-# unmanaged (no final newline)\n\\ No newline at end of file\n', out['diff'])

    def test_grub_new_entry_then_noop(self):
        cfg = self.config('grub.cfg', GRUB)
        args = ('--id', 'added', '--etiqueta', 'Added', '--kernel', '/kernel', '--initrd', '/ramdisk')
        with mock.patch.object(menus.common, 'disponible', return_value='/grub-script-check'), mock.patch.object(menus, 'grub_check'):
            rc, out, err = self.call(cfg, *args, inputs=self.consent(cfg))
            self.assertEqual(rc, 0, err)
            self.assertEqual(cfg.read_bytes(), GRUB + b'menuentry "Added" --id added {\n'
                             b'    linux /kernel\n    initrd /ramdisk\n}\n')
            rc, out, err = self.call(cfg, *args)
            self.assertEqual(rc, 0, err)
            self.assertFalse(out['changed'])

    def test_grub_missing_checker_and_rejected_candidate(self):
        cfg = self.config('grub.cfg', GRUB)
        with mock.patch.object(menus.common, 'disponible', return_value=None):
            rc, _, err = self.edit(cfg, '--dry-run')
        self.assertEqual(rc, 2)
        self.assertIn('grub-script-check', err)
        with mock.patch.object(menus.common, 'disponible', return_value='/grub-script-check'), \
                mock.patch.object(menus, 'grub_check', side_effect=[None, ValueError('bad checker output')]):
            rc, _, err = self.edit(cfg, inputs=self.consent(cfg))
        self.assertEqual(rc, 3)
        self.assertIn('bad checker output', err)
        self.assertEqual(cfg.read_bytes(), GRUB)
        self.no_temp()

    def test_requires_exact_tty_phrase_and_backup_ack(self):
        cfg = self.config('syslinux.cfg', SYS)
        exact = self.consent(cfg).splitlines()[0]
        for inputs in (None, '', exact + ' \nVACIO\n', exact + '\nrespaldo\n'):
            with self.subTest(inputs=inputs):
                rc, _, err = self.edit(cfg, inputs=inputs)
                self.assertEqual(rc, 2, err)
                self.assertEqual(cfg.read_bytes(), SYS)
                self.no_temp()
        rc, _, err = self.edit(cfg, inputs=exact + '\nVACIO\n')
        self.assertEqual(rc, 0, err)

    def test_parse_usage_and_bad_input_never_write(self):
        syslinux = self.config('syslinux.cfg', SYS + b'\nCOM32 menu.c32\n')
        grub = self.config('grub.cfg', GRUB + b'if true; then\nfi\n')
        self.assertEqual(self.edit(syslinux)[0], 3)
        self.assertEqual(self.edit(grub)[0], 3)
        self.assertEqual(self.call(grub, '--listar', '--id', 'x')[0], 2)
        self.assertEqual(self.call(grub, '--id', 'x')[0], 2)
        self.assertEqual(self.edit(grub, '--append', 'ro # would be truncated')[0], 2)
        other = self.config('custom.conf', SYS)
        self.assertEqual(self.call(other, '--listar')[0], 2)
        self.assertEqual(syslinux.read_bytes(), SYS + b'\nCOM32 menu.c32\n')
        self.assertEqual(grub.read_bytes(), GRUB + b'if true; then\nfi\n')
        self.no_temp()

    def test_read_only_includes_and_duplicate_ids(self):
        cfg = self.config('syslinux.cfg', b'DEFAULT stable\nINCLUDE sub.cfg\nLABEL other\nKERNEL /other\n')
        sub = self.config('sub.cfg', b'LABEL stable\nKERNEL vmlinuz\n')
        rc, out, err = self.call(cfg, '--listar')
        self.assertEqual(rc, 0, err)
        self.assertEqual([e['id'] for e in out['entries']], ['stable', 'other'])
        self.assertEqual(self.edit(cfg)[0], 2)
        sub.write_bytes(b'LABEL other\nKERNEL vmlinuz\n')
        self.assertEqual(self.call(cfg, '--listar')[0], 3)
        self.no_temp()

    def test_include_cycle_traversal_depth_symlink_and_device_refusal(self):
        cfg = self.config('syslinux.cfg', b'INCLUDE sub.cfg\n')
        sub = self.config('sub.cfg', b'INCLUDE syslinux.cfg\n')
        self.assertEqual(self.call(cfg, '--listar')[0], 3)
        sub.write_bytes(b'INCLUDE ../outside.cfg\n')
        self.assertEqual(self.call(cfg, '--listar')[0], 3)
        for i in range(menus.MAX_DEPTH + 1):
            self.config(str(i), ('INCLUDE %d\n' % (i + 1)).encode())
        sub.write_bytes(b'INCLUDE 0\n')
        rc, _, err = self.call(cfg, '--listar')
        self.assertEqual(rc, 3)
        self.assertIn('include_cycle_or_depth', err)
        sub.unlink()
        sub.symlink_to(cfg)
        self.assertNotEqual(self.call(cfg, '--listar')[0], 0)
        sub.unlink()
        os.mkfifo(str(sub))
        self.assertEqual(self.call(cfg, '--listar')[0], 2)
        self.no_temp()

    def test_reports_broken_partition_and_default_with_literal_refs(self):
        cfg = self.config('grub.cfg', GRUB.replace(b'/old quiet', b'(hd0,gpt2)/old root=PARTUUID=12345678-01'))
        image = self.root / 'disk.img'
        mbr = bytearray(512)
        struct.pack_into('<I', mbr, 440, 0x12345678)
        mbr[450] = 0x83
        struct.pack_into('<II', mbr, 454, 2048, 4096)
        mbr[510:] = b'\x55\xaa'
        with image.open('wb') as f:
            f.write(mbr)
            f.truncate(64 * 1024 * 1024)
        with mock.patch.object(menus.common, 'disponible', return_value=None):
            rc, out, err = self.call(cfg, '--listar', '--imagen', str(image))
        self.assertEqual(rc, 0, err)
        self.assertEqual(out['warnings'], [{'code': 'missing_partition', 'ref': '(hd0,gpt2)',
                                             'file': 'grub.cfg', 'line': 5}])
        self.assertIn('(hd0,gpt2)', err)
        sys_cfg = self.config('syslinux.cfg', b'DEFAULT missing\nLABEL stable\nKERNEL /old\n'
                              b'APPEND root=PARTUUID=12345678-03 root=/dev/sda1\n')
        rc, out, err = self.call(sys_cfg, '--listar', '--imagen', str(image))
        self.assertEqual(rc, 0, err)
        self.assertEqual([(w['code'], w['ref']) for w in out['warnings']],
                         [('missing_default', 'missing'), ('missing_partition', 'PARTUUID=12345678-03'),
                          ('unverified_partition', '/dev/sda1')])

    def test_gpt_4kn_partition_and_corrupt_table_are_distinguished(self):
        image = gpt(self.root / 'disk.img', sector=4096)
        raw = GRUB.replace(b"'hd0,msdos1'", b"'hd0,gpt1'").replace(b'/old quiet', b'(hd0,gpt2)/old')
        cfg = self.config('grub.cfg', raw)
        opts = ('--listar', '--imagen', str(image), '--sector', '4096')
        with mock.patch.object(menus.common, 'disponible', return_value=None):
            rc, out, err = self.call(cfg, *opts)
            self.assertEqual(rc, 0, err)
            self.assertEqual([(w['code'], w['ref']) for w in out['warnings']],
                             [('missing_partition', '(hd0,gpt2)')])
            with image.open('r+b') as f:
                f.seek(-4096, os.SEEK_END)
                f.write(b'BROKEN!!')
            rc, out, err = self.call(cfg, *opts)
        self.assertEqual(rc, 0, err)
        self.assertEqual([(w['code'], w['ref']) for w in out['warnings']],
                         [('unverified_partition', '(hd0,gpt1)'), ('unverified_partition', '(hd0,gpt2)')])
        self.assertEqual(cfg.read_bytes(), raw)

    def test_syslinux_checks_byte_limit_included_files(self):
        cfg = self.config('syslinux.cfg', b'INCLUDE sub.cfg\n')
        self.config('sub.cfg', ('#' + 'á' * (menus.SYS_LINE // 2) + '\n').encode('utf-8'))
        rc, _, err = self.call(cfg, '--listar')
        self.assertEqual(rc, 3)
        self.assertIn('syslinux_line_limit', err)

    def test_dry_run_and_rename_failure_preserve_original_and_cleanup(self):
        cfg = self.config('syslinux.cfg', SYS)
        rc, out, err = self.edit(cfg, '--dry-run')
        self.assertEqual(rc, 0, err)
        self.assertTrue(out['dry_run'])
        self.assertIn('Nuevo menú', out['diff'])
        self.assertEqual(cfg.read_bytes(), SYS)
        self.no_temp()
        inode = cfg.stat().st_ino
        with mock.patch.object(menus.os, 'replace', side_effect=OSError('injected rename failure')):
            rc, _, err = self.edit(cfg, inputs=self.consent(cfg))
        self.assertEqual(rc, 3)
        self.assertIn('injected rename failure', err)
        self.assertEqual(cfg.read_bytes(), SYS)
        self.assertEqual(cfg.stat().st_ino, inode)
        self.no_temp()

    def test_failed_readback_restores_original(self):
        cfg = self.config('syslinux.cfg', SYS)
        original = menus.snapshot
        injected = []

        def fail_readback(fd, name):
            data, st = original(fd, name)
            if name == cfg.name and b'KERNEL /new' in data:
                injected.append(True)
                raise OSError('injected bad readback')
            return data, st

        with mock.patch.object(menus, 'snapshot', side_effect=fail_readback):
            rc, _, err = self.edit(cfg, inputs=self.consent(cfg))
        self.assertEqual(rc, 3)
        self.assertEqual(injected, [True])
        self.assertEqual(cfg.read_bytes(), SYS)
        self.no_temp()

    def test_concurrent_root_or_include_edit_is_not_overwritten(self):
        sub = self.config('sub.cfg', b'LABEL other\nKERNEL /other\n')
        cfg = self.config('syslinux.cfg', SYS + b'\r\nINCLUDE sub.cfg\r\n')
        original = cfg.read_bytes()
        for path in (cfg, sub):
            def race(*args):
                path.write_bytes(path.read_bytes() + b'\n# concurrent edit\n')
            with mock.patch.object(menus, 'confirm', side_effect=race):
                rc, _, err = self.edit(cfg)
            self.assertEqual(rc, 3, err)
            self.assertIn('file_changed', err)
            self.assertIn(b'# concurrent edit', path.read_bytes())
            self.assertNotIn(b'KERNEL /new', cfg.read_bytes())
            self.no_temp()
        self.assertTrue(cfg.read_bytes().startswith(original))

    def test_external_replacement_after_rename_preserves_external_file_and_backup(self):
        cfg = self.config('syslinux.cfg', SYS)
        external = b'LABEL external\nKERNEL /external\n'
        replacement = self.config('external.tmp', external)
        original = menus.snapshot

        def race_after_rename(fd, name):
            data, st = original(fd, name)
            if name == cfg.name and b'KERNEL /new' in data:
                os.replace(str(replacement), str(cfg))
                raise ValueError('injected external edit during readback')
            return data, st

        with mock.patch.object(menus, 'snapshot', side_effect=race_after_rename):
            rc, _, err = self.edit(cfg, inputs=self.consent(cfg))
        self.assertEqual(rc, 3)
        self.assertIn('concurrent_edit_after_rename', err)
        self.assertEqual(cfg.read_bytes(), external)
        backups = list(self.root.glob('*.bak'))
        self.assertEqual(len(backups), 1)
        self.assertIn(str(backups[0]), err)
        self.assertEqual(backups[0].read_bytes(), SYS)

    def test_symlink_and_hardlink_rejected_for_writes(self):
        cfg = self.config('syslinux.cfg', SYS)
        symlink = self.root / 'alias.conf'
        symlink.symlink_to(cfg)
        self.assertEqual(self.edit(symlink, '--formato', 'syslinux')[0], 2)
        os.link(str(cfg), str(self.root / 'hardlink'))
        self.assertEqual(self.edit(cfg)[0], 2)
        self.assertEqual(cfg.read_bytes(), SYS)
        self.no_temp()


if __name__ == '__main__':
    unittest.main()
