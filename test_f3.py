"""Frozen upstream F3 output, guards, command boundaries and honest results."""
import argparse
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

import extras_capacidad as cap
import extras_comun as common
from extras_seguridad import Bloqueo

SIZE = 64 * 1024 * 1024


def probe_output(usable=SIZE, kind=None, order=9):
    headline = "Good news: The device `target' is the real thing" if not kind else "Bad news: The device `target' is a counterfeit of type " + kind
    block = 1 << order
    return headline + '\nDevice geometry:\n' + (
        ' *Usable* size: %.2f MiB (%d blocks)\n Announced size: 64.00 MiB (%d blocks)\n Physical block size: %d.00 Bytes (2^%d Bytes)\n' %
        (usable / cap.MIB, usable // block, SIZE // block, block, order))


def read_output(lost=0):
    values = [('Data OK', 32768 - lost), ('Data LOST', lost),
              ('Corrupted', lost), ('Slightly changed', 0), ('Overwritten', 0)]
    return '\n'.join('%s: %.2f MiB (%d sectors)' % (k, n * 512 / cap.MIB, n) for k, n in values)


class TTY(io.StringIO):
    def isatty(self):
        return True


class F3(unittest.TestCase):
    def test_exact_counts_and_units(self):
        for unit, text in [(1, '512.00 Bytes (512 blocks)'), (512, '1.00 KiB (2 blocks)'),
                           (4096, '1.00 MiB (256 blocks)'), (512, '1.00 GiB (2097152 blocks)'),
                           (4096, '1.00 TiB (268435456 blocks)')]:
            self.assertGreater(cap.cantidad(text, unit), 0)
        self.assertEqual(cap.cantidad('1.00 MiB (2049 blocks)', 512), 1049088)
        for bad in ('1 GB (1 blocks)', '-1 MiB (1 blocks)', '1.00 MiB (1 blocks)'):
            with self.assertRaises(ValueError):
                cap.cantidad(bad, 512)

    def test_probe_healthy_512_4096(self):
        for order in (9, 12):
            data = cap.parse_probe(probe_output(order=order), 0, SIZE)
            self.assertEqual(data['rc'], 0)
            self.assertEqual(data['measured_bytes'], SIZE)
            self.assertEqual(data['verified_prefix_bytes'], 0)  # probe alone is not proof

    def test_probe_discard_alias(self):
        for kind, mechanism in [('limbo', 'discard'), ('wraparound', 'alias'), ('chain', 'alias')]:
            for rc in (0, 102, 103, 104):
                data = cap.parse_probe(probe_output(16 * cap.MIB, kind), rc, SIZE)
                self.assertEqual((data['rc'], data['measured_bytes'], data['mechanism']), (1, 16 * cap.MIB, mechanism))

    def test_unknown_eio_rc_geometry_inconclusive(self):
        for text, rc, size in [('unknown success', 0, SIZE), (probe_output() + '\nInput/output error', 0, SIZE),
                               (probe_output(), 1, SIZE), (probe_output(), -15, SIZE),
                               (probe_output(), 0, SIZE + 512), (probe_output() + '\n Announced size: 64.00 MiB (131072 blocks)', 0, SIZE),
                               (probe_output(16 * cap.MIB), 0, SIZE)]:
            self.assertEqual(cap.parse_probe(text, rc, size)['rc'], 3)

    def test_f3read_scope_never_prefix(self):
        for lost, rc in ((0, 0), (10, 1)):
            data = cap.parse_read(read_output(lost), rc, SIZE)
            self.assertEqual(data['rc'], rc)
            self.assertEqual(data['verified_prefix_bytes'], 0)
            self.assertEqual(data['scope'], 'free_space')
        for text in ('unknown', read_output() + '\nWARNING: Not all data was read due to I/O error(s)', read_output() + '\nMissing file 2.h2w'):
            self.assertEqual(cap.parse_read(text, 0, SIZE)['rc'], 3)

    def test_missing_and_dry_run_no_open_or_execution(self):
        with tempfile.TemporaryDirectory() as td:
            image = Path(td) / 'own.img'
            with image.open('wb') as f:
                f.truncate(SIZE)
            for dry, expected in ((False, 2), (True, 0)):
                argv = ['medir', '--imagen', str(image), '--json'] + (['--dry-run'] if dry else [])
                out = io.StringIO()
                with mock.patch.object(common, 'disponible', return_value=None), mock.patch.object(cap.os, 'open', side_effect=AssertionError('no target open')), mock.patch.object(cap.subprocess, 'run', side_effect=AssertionError('no command')), contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(cap.main(argv), expected)
                data = json.loads(out.getvalue())
                self.assertEqual(data['mode'], 'medir')
                if not dry:
                    self.assertEqual(data['package'], 'f3')
                    self.assertEqual(data['fallback'], 'superficie')

    def test_tty_phrase_second_confirmation_and_cancellation(self):
        for answer, tty in [('MEDIR loop0 64\nVACIO\n', False), ('wrong\n', True),
                            ('MEDIR loop0 64\n\n', True), ('MEDIR loop0 64\nRESPALDO\n', True),
                            ('MEDIR loop0 64\nVACIO\n', True)]:
            stream = TTY(answer) if tty else io.StringIO(answer)
            with mock.patch.object(sys, 'stdin', stream), mock.patch.object(sys, 'stderr', TTY()):
                if answer.endswith(('RESPALDO\n', 'VACIO\n')) and tty:
                    cap.consent('/dev/loop0', 64, True, ['identity'])
                else:
                    with self.assertRaises(Bloqueo):
                        cap.consent('/dev/loop0', 64, True)

    def test_probe_cancellation_no_open_or_command(self):
        args = argparse.Namespace(dry_run=False, dispositivo='/dev/loop0', ruta='/dev/loop0', huella=[], json=True, modo='medir')
        with mock.patch.object(common, 'disponible', return_value='/usr/bin/f3probe'), mock.patch.object(sys, 'stdin', TTY('wrong\n')), mock.patch.object(sys, 'stderr', TTY()), mock.patch.object(cap.os, 'open', side_effect=AssertionError('no write')), mock.patch.object(cap.subprocess, 'run', side_effect=AssertionError('no command')):
            with self.assertRaises(Bloqueo):
                cap.probe(args, SIZE)

    def test_probe_identity_and_pattern_reconciliation(self):
        # The real block boundary is mocked, not a production bypass flag.
        for verified, expected in [(SIZE, 0), (0, 3)]:
            args = argparse.Namespace(dry_run=False, dispositivo='/dev/loop0', ruta='/dev/loop0', huella=[], identidad=[1], sector=512, json=True, modo='medir')
            result = subprocess.CompletedProcess([], 0, probe_output(), '')
            with mock.patch.object(common, 'disponible', return_value='/usr/bin/f3probe'), mock.patch.object(cap, 'consent'), mock.patch.object(cap, 'revalidar', return_value=[]) as validate, mock.patch.object(cap.os, 'open', return_value=99), mock.patch.object(cap.os, 'close') as close, mock.patch.object(cap.os, 'fstat'), mock.patch.object(common, 'identidad', return_value=[1]), mock.patch.object(cap.subprocess, 'run', return_value=result) as run, mock.patch.object(cap, 'verificar_patron', return_value=dict(rc=0 if verified else 3, verified_prefix_bytes=verified, mechanism=None)), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(cap.probe(args, SIZE), expected)
                self.assertEqual(run.call_args[1]['pass_fds'], (99,))
                self.assertEqual(run.call_args[0][0][-1], '/proc/self/fd/99')
                self.assertEqual(run.call_args[1]['env']['LC_ALL'], 'C')
                self.assertGreaterEqual(validate.call_count, 4)
                close.assert_called_once_with(99)

    def test_volume_mount_security(self):
        rows = '1 0 8:1 / / rw - ext4 /dev/sda1 rw\n2 1 8:2 / /media/test rw - vfat /dev/sda2 rw\n'
        st = mock.Mock(st_dev=os.makedev(8, 2), st_ino=10)
        with mock.patch.object(cap.os.path, 'isdir', return_value=True), mock.patch.object(common, 'sin_enlaces'), mock.patch('builtins.open', mock.mock_open(read_data=rows)), mock.patch.object(cap.os, 'stat', return_value=st):
            self.assertEqual(cap.mount_record('/media/test')[0][2], '8:2')
            for path in ('/', '/boot', '/media/absent'):
                with self.assertRaises(Bloqueo):
                    cap.mount_record(path)
        for bad in (rows.replace('8:2', '8:1'), rows.replace('/dev/sda2', 'tmpfs'), rows + '3 2 8:3 / /media/test/nested rw - ext4 /dev/sda3 rw\n'):
            with mock.patch.object(cap.os.path, 'isdir', return_value=True), mock.patch.object(common, 'sin_enlaces'), mock.patch('builtins.open', mock.mock_open(read_data=bad)):
                with self.assertRaises(Bloqueo):
                    cap.mount_record('/media/test')

    def test_volume_write_read_and_retained_work(self):
        for write_rc, read_rc, expected in ((0, 0, 0), (0, 1, 1), (1, 0, 3)):
            with tempfile.TemporaryDirectory() as td:
                args = argparse.Namespace(volumen=td, dry_run=False, modo='medir', json=True)
                fs = mock.Mock(f_blocks=SIZE, f_frsize=1)
                outputs = [subprocess.CompletedProcess([], write_rc, '', ''), subprocess.CompletedProcess([], read_rc, read_output(10 if read_rc else 0), '')]
                out = io.StringIO()
                with mock.patch.object(cap, 'mount_record', return_value=(['owned'], (1, 2))), mock.patch.object(cap.os, 'statvfs', return_value=fs), mock.patch.object(cap.os, 'geteuid', return_value=1000), mock.patch.object(cap, 'consent'), mock.patch.object(common, 'disponible', side_effect=lambda n: '/usr/bin/' + n), mock.patch.object(common, 'ejecutar', side_effect=outputs) as run, contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(cap.volumen(args), expected)
                data = json.loads(out.getvalue())
                self.assertTrue(Path(data['work_dir']).is_dir())
                self.assertEqual(run.call_count, 1 if write_rc else 2)

    def test_legacy_f3_binary_units(self):
        for order in (9, 12):
            output = probe_output(order=order).replace('MiB', 'MB')
            self.assertEqual(cap.parse_probe(output, 0, SIZE)['measured_bytes'], SIZE)
        self.assertEqual(cap.parse_read(read_output().replace('MiB', 'MB'), 0, SIZE)['rc'], 0)
        self.assertEqual(cap.cantidad('1.00 GB (2097152 blocks)', 512), 1024 ** 3)

    def test_volume_cancel_second_prompt_before_creating_files(self):
        with tempfile.TemporaryDirectory() as td:
            args = argparse.Namespace(volumen=td, dry_run=False, modo='medir', json=True)
            fs = mock.Mock(f_blocks=SIZE, f_frsize=1)
            for second in ('', 'no\n'):
                phrase = 'MEDIR %s %d\n' % (Path(td).name, SIZE)
                with mock.patch.object(cap, 'mount_record', return_value=(['owned'], (1, 2))), mock.patch.object(cap.os, 'statvfs', return_value=fs), mock.patch.object(cap.os, 'geteuid', return_value=1000), mock.patch.object(common, 'disponible', return_value='/usr/bin/f3write'), mock.patch.object(sys, 'stdin', TTY(phrase + second)), mock.patch.object(sys, 'stderr', TTY()), mock.patch.object(cap.tempfile, 'mkdtemp', side_effect=AssertionError('no files before consent')):
                    with self.assertRaisesRegex(Bloqueo, 'backup_or_empty_required'):
                        cap.volumen(args)
            self.assertEqual(list(Path(td).iterdir()), [])

    def test_write_identity_backing_mtime_only(self):
        args = argparse.Namespace(ruta='/dev/loop0', sector=512, identidad=(1,), huella=[SIZE, 512, ['diskseq', '100'], ['backing', 4, 5, SIZE, 123]])
        current = [SIZE, 512, ['diskseq', '100'], ['backing', 4, 5, SIZE, 456]]
        with mock.patch.object(common, 'sin_enlaces'), mock.patch.object(common, 'bloque_meta', return_value=(SIZE, 512)), mock.patch.object(common, 'identidad', return_value=(1,)), mock.patch.object(common, 'huella_bloque', return_value=current), mock.patch.object(cap.os, 'stat'):
            with self.assertRaises(Bloqueo):
                cap.revalidar(args, SIZE)
            self.assertEqual(cap.revalidar(args, SIZE, escrito=True), current)
            current[-1] = ['backing', 4, 999, SIZE, 456]  # replacement inode
            with self.assertRaises(Bloqueo):
                cap.revalidar(args, SIZE, escrito=True)

    def test_menu_help_es_identical_to_m1_and_en_smoke(self):
        root = Path(__file__).resolve().parent
        # Limitación conocida (revisión Codex 18-12): el baseline corre con
        # los catálogos ACTUALES, así que este test garantiza identidad del
        # SCRIPT, no del catálogo histórico; el mapeo de marca es el único
        # delta explícitamente aprobado y el script M1 no colisiona con él.
        baseline = subprocess.check_output(['git', 'show', 'ad7d1ae:forja_sd.sh']).decode()
        # el renombrado forja→forge es cosmético: normalizamos el baseline con
        # el mismo mapeo mecánico para seguir exigiendo identidad byte a byte
        for viejo, nuevo in (('forja_sd.sh', 'forge_media.sh'),
                             ('forja_sd', 'forge_media'),
                             ('forja-sd', 'forge-media'),
                             ('FORJA_', 'FORGE_')):
            baseline = baseline.replace(viejo, nuevo)
        with tempfile.TemporaryDirectory() as td:
            old = Path(td) / 'forge_media.sh'
            old.write_text(baseline)
            (Path(td) / 'i18n.py').symlink_to(root / 'i18n.py')
            (Path(td) / 'i18n').symlink_to(root / 'i18n', target_is_directory=True)
            env = dict(os.environ, XDG_CONFIG_HOME=td)
            env.pop('FORGE_LANG', None)
            env.pop('FORGE_I18N_DIR', None)
            for flags in ([], ['--help']):
                def run(path):
                    return subprocess.run(['bash', str(path)] + flags, input='0\n', stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, env=env, timeout=60)
                a, b = run(old), run(root / 'forge_media.sh')
                self.assertEqual((a.returncode, a.stdout, a.stderr), (b.returncode, b.stdout, b.stderr))
            r = subprocess.run(['bash', str(root / 'forge_media.sh'), '--lang', 'en', '--dry-run'], input='3\n1\n0\n0\n0\n', stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, env=env, timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn('measure capacity (F3)', r.stdout)
            self.assertIn('destructive block test', r.stderr)
            self.assertNotIn('Plan: ', r.stdout)


if __name__ == '__main__':
    unittest.main()
