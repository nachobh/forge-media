import contextlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest import mock
import os
import re

import extras_iso as iso


GRUB = shutil.which('grub-mkrescue')
XORRISO = shutil.which('xorriso')
QEMU = shutil.which('qemu-system-x86_64')
GRUB_TARGETS = all(Path('/usr/lib/grub', target, 'modinfo.sh').is_file()
                   for target in ('i386-pc', 'x86_64-efi'))


def real_tools_env(stage=None):
    # Integration only: optionally use Debian packages unpacked into scratch.
    result = {'PATH': os.environ['PATH'], 'LC_ALL': 'C', 'HOME': '/nonexistent'}
    if os.environ.get('LD_LIBRARY_PATH'):
        result['LD_LIBRARY_PATH'] = os.environ['LD_LIBRARY_PATH']
    if stage is not None:
        result['TMPDIR'] = iso.fdpath(stage)
    return result


def invoke(*args):
    with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
        rc = iso.main(['--json'] + list(map(str, args)))
    return rc, json.loads(out.getvalue()) if out.getvalue() else None, err.getvalue()


@unittest.skipUnless(GRUB and XORRISO and GRUB_TARGETS, 'requires grub-mkrescue, BIOS+EFI modules and xorriso')
class RealElTorito(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        env = mock.patch.object(iso, 'tools_env', real_tools_env)
        resolver = mock.patch.object(iso, 'tool', side_effect=shutil.which)
        env.start()
        resolver.start()
        self.addCleanup(env.stop)
        self.addCleanup(resolver.stop)
        self.inner = self.root / 'inner.payload'  # Intentionally not .iso.
        self.make(self.root / 'inner', self.inner, iso.PROFILE_CONFIG)

    def make(self, tree, image, config):
        cfg = tree / 'boot' / 'grub' / 'grub.cfg'
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_bytes(config)
        code, result, error = invoke('--arbol', tree, '--salida', image)
        self.assertEqual(code, 0, error)
        self.assertTrue(image.is_file())
        self.assertEqual({row['platform'] for row in result['el_torito'] if row['bootable']}, {'BIOS', 'UEFI'})

    def test_real_bios_efi_catalog_profile_and_extraction(self):
        code, report, error = invoke('--inspeccionar', self.inner)
        self.assertEqual(code, 0, error)
        self.assertEqual({row['platform'] for row in report['el_torito']}, {'BIOS', 'UEFI'})
        code, report, error = invoke('--autoentrada', self.inner)
        self.assertEqual(code, 0, error)
        entry = report['inventory'][0]
        self.assertEqual(entry['profile'], iso.PROFILE)
        self.assertIn('loopback forja_iso "/iso/inner.payload"', entry['grub'])
        self.assertIn('configfile (forja_iso)/boot/grub/grub.cfg', entry['grub'])
        recovered = self.root / 'recovered'
        code, _, error = invoke('--extraer', self.inner, '--salida', recovered)
        self.assertEqual(code, 0, error)
        self.assertEqual((recovered / 'boot' / 'grub' / 'grub.cfg').read_bytes(), iso.PROFILE_CONFIG)

    @unittest.skipUnless(QEMU, 'requires qemu-system-x86_64')
    def test_qemu_renders_inner_menu_via_generated_loopback_and_configfile(self):
        tree = self.root / 'outer'
        (tree / 'iso').mkdir(parents=True)
        shutil.copyfile(str(self.inner), str(tree / 'iso' / self.inner.name))
        code, report, error = invoke('--autoentrada', tree / 'iso')
        self.assertEqual(code, 0, error)
        snippet = report['inventory'][0]['grub']
        markers = (b'FORJA-INNER-COPPER-4D21', b'FORJA-INNER-INDIGO-8C70')
        outer_config = (b'serial --unit=0 --speed=115200\nterminal_input serial\nterminal_output serial\n'
                        b'set timeout=0\nset default=0\n' + snippet.encode('ascii'))
        self.assertTrue(all(marker not in outer_config for marker in markers))
        outer = self.root / 'outer.iso'
        self.make(tree, outer, outer_config)
        serial = self.root / 'qemu.serial'
        stderr = self.root / 'qemu.stderr'
        with stderr.open('wb') as log, subprocess.Popen(
                [QEMU, '-accel', 'tcg', '-m', '128', '-cdrom', str(outer), '-boot', 'd',
                 '-snapshot', '-display', 'none', '-nic', 'none', '-no-reboot', '-monitor', 'none',
                 '-serial', 'file:' + str(serial)], stdout=subprocess.DEVNULL, stderr=log,
                env=real_tools_env()) as vm:
            try:
                deadline = time.monotonic() + 45
                output = b''
                while time.monotonic() < deadline and vm.poll() is None:
                    if serial.exists():
                        output = re.sub(rb'\x1b\[[0-?]*[ -/]*[@-~]', b'', serial.read_bytes())
                        if all(marker in output for marker in markers):
                            break
                    time.sleep(0.1)
                self.assertTrue(all(marker in output for marker in markers),
                                repr(output[-3000:]) + '\n' + stderr.read_text(errors='replace'))
            finally:
                if vm.poll() is None:
                    vm.terminate()
                    try:
                        vm.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        vm.kill()
                        vm.wait(timeout=5)


if __name__ == '__main__':
    unittest.main()
