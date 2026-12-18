#!/usr/bin/env python3
"""M4 boot loaders on a verified private image copy, never on a user device."""
import argparse
import contextlib
import ctypes
import errno
import fcntl
import json
import os
import re
import shutil
import signal
import stat
import struct
import subprocess
import sys
import tempfile
import time

import extras_comun as common
import extras_particiones as images
from i18n import t

BIOS_BOOT = '21686148-6449-6e6f-744e-656564454649'
ESP = 'c12a7328-f81f-11d2-ba4b-00a0c93ec93b'
GRUB = '/usr/lib/grub'
SYSLINUX = '/usr/lib/syslinux'
PACKAGES = {'grub-install': 'grub2-common', 'losetup': 'util-linux',
            'blkid': 'util-linux', 'mount': 'mount', 'umount': 'mount',
            'syslinux': 'syslinux', 'extlinux': 'extlinux', 'dpkg-query': 'dpkg',
            'mcopy': 'mtools', 'mattrib': 'mtools'}


def blocked(reason):
    raise common.Bloqueo(t('boot.blocked', 'Instalación rechazada: {reason}', reason=reason))


def missing(tool, package):
    common.fallo(t('boot.missing', 'Falta {tool}; instala el paquete {package}.',
                   tool=tool, package=package))


def required(name):
    binary = common.disponible(name)
    if not binary:
        missing(name, PACKAGES[name])
    return binary


def command(argv, size=0, pass_fds=()):
    p = subprocess.run(argv, pass_fds=pass_fds, start_new_session=True,
                       stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       env={'LC_ALL': 'C', 'PATH': common.PATH, 'HOME': '/'},
                       timeout=60 + size // (256 * 1024))
    if p.returncode:
        details = p.stderr.decode('utf-8', 'replace').strip()[:4096]
        raise OSError(t('boot.command', 'Falló {tool}: {detail}',
                        tool=os.path.basename(argv[0]), detail=details))
    return p.stdout.decode('utf-8', 'replace')


def installer(loader, tools, disk, child, boot, esp=None):
    if loader.startswith('grub'):
        base = [tools['grub-install'], '--boot-directory', boot]
        yield base + ['--target=i386-pc', '--directory', os.path.join(GRUB, 'i386-pc'), disk]
        if esp:
            yield base + ['--target=x86_64-efi', '--directory', os.path.join(GRUB, 'x86_64-efi'),
                          '--efi-directory', esp, '--removable', '--no-nvram']
    elif loader == 'syslinux':
        yield [tools[loader], '--install', child]
    else:
        yield [tools[loader], '--install', boot]


def dependencies(args):
    grub = args.cargador.startswith('grub')
    tools = {n: required(n) for n in ('losetup', 'blkid', 'mount', 'umount',
                                      'grub-install' if grub else args.cargador)}
    if args.cargador == 'syslinux':
        required('mcopy')
        required('mattrib')
    targets = ('i386-pc', 'x86_64-efi') if args.esp else ('i386-pc',)
    if grub:
        for target in targets:
            path = os.path.join(GRUB, target)
            if not all(os.path.isfile(os.path.join(path, n)) for n in ('modinfo.sh', 'normal.mod', 'moddep.lst')):
                missing(target, 'grub-pc-bin' if target == 'i386-pc' else 'grub-efi-amd64-bin')
            with open(os.path.join(path, 'modinfo.sh'), encoding='ascii') as f:
                info = f.read(16384)
            cpu, platform = target.split('-', 1)
            if not all(re.search(r'^%s=[\'\"]?%s[\'\"]?$' % (key, val), info, re.M)
                       for key, val in (('grub_modinfo_target_cpu', cpu), ('grub_modinfo_platform', platform))):
                blocked('incompatible_grub_target:' + target)
    return tools


def modules(args):
    """Only copy BIOS modules identical to the matching packaged build."""
    if not (args.modulo or args.mbr):
        return {}, None
    query = required('dpkg-query')
    try:
        versions = command([query, '-W', '-f=${db:Status-Status} ${Version}\\n', args.cargador, 'syslinux-common'])
    except OSError:
        missing('syslinux-common', 'syslinux-common')
    pairs = [s.split() for s in versions.splitlines()]
    if len(pairs) != 2 or any(len(p) != 2 or p[0] != 'installed' for p in pairs):
        missing('syslinux-common', 'syslinux-common')
    if len({re.sub(r'\+b\d+$', '', p[1]) for p in pairs}) != 1:
        blocked('incompatible_syslinux_version')
    blobs = {}
    for mod in args.modulo:
        name = os.path.basename(mod)
        if not re.fullmatch(r'[a-zA-Z0-9_+-]{1,63}\.c32', name) or name in blobs or name.lower() == 'ldlinux.c32':
            blocked('invalid_syslinux_module:' + name)
        expected = os.path.join(SYSLINUX, 'modules', 'bios', name)
        if not os.path.isfile(expected):
            blocked('unknown_bios_module:' + name)
        with open(expected, 'rb') as f:
            content = f.read(2 * common.CHUNK + 1)
        path, before = images.metadata(mod)
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        try:
            images.stable(fd, path, images.signature(before))
            if not content or len(content) > 2 * common.CHUNK or before.st_size != len(content) or images.read_at(fd, 0, len(content)) != content:
                blocked('incompatible_syslinux_module:' + name)
            images.stable(fd, path, images.signature(before))
        finally:
            os.close(fd)
        blobs[name] = content
    mbr = None
    if args.mbr:
        path = os.path.join(SYSLINUX, 'mbr', 'mbr.bin')
        if not os.path.isfile(path):
            missing('mbr.bin', 'syslinux-common')
        with open(path, 'rb') as f:
            mbr = f.read(441)
        if len(mbr) != 440:
            blocked('invalid_mbr_blob')
    return blobs, mbr


def geometry(args, table, sector):
    parts = {p['index']: p for p in table['partitions']}
    layout = table['table']
    if table['errors'] or layout not in ('dos', 'gpt'):
        blocked('invalid_partition_table')
    boot = parts.get(args.particion)
    if not boot or boot['type'] in ('05', '0f', '85', 'ee', BIOS_BOOT):
        blocked('invalid_boot_partition')
    writes = [(boot['start'] * sector, (boot['start'] + boot['sectors']) * sector)]
    esp = None
    if args.esp:
        esp = parts.get(args.esp)
        if layout != 'gpt' or not esp or esp['type'] != ESP or esp is boot:
            blocked('invalid_esp')
        writes.append((esp['start'] * sector, (esp['start'] + esp['sectors']) * sector))
    if args.cargador.startswith('grub') or args.mbr:
        writes.append((0, 440))  # Keep disk signature and partition entries.
    if args.cargador.startswith('grub'):
        if layout == 'gpt':
            bios = [p for p in parts.values() if p['type'] == BIOS_BOOT and p['sectors'] >= 2048]
            if len(bios) != 1:
                blocked('gpt_bios_boot_partition_required')
            slot = bios[0]
            writes.append((slot['start'] * sector, (slot['start'] + slot['sectors']) * sector))
        else:
            end = min(p['start'] for p in parts.values()) * sector
            if end < 1024 * 1024:
                blocked('dos_embedding_gap_required')
            writes.append((sector, end))
    if args.mbr and (layout != 'dos' or args.particion > 4 or not boot['bootable'] or
                     sum(bool(p['bootable']) for p in parts.values()) != 1):
        blocked('single_active_primary_partition_required')
    return boot, esp, sorted(writes)


def guard_ranges(fd, size, allowed):
    result, start = [], 0
    for a, b in allowed + [(size, size)]:
        if a < start or b < a or b > size:
            blocked('overlapping_write_ranges')
        result.append((start, a - start, images.digest(fd, start, a - start)))
        start = b
    return result


def namespace():
    # Never propagate a temporary mount back to the caller's namespace.
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.unshare(0x00020000) or libc.mount(None, b'/', None, 1 << 18 | 16384, None):
        blocked('private_mount_namespace_unavailable')


@contextlib.contextmanager
def interrupts():
    notified = []
    def remember(number, frame):
        notified.append(number)
    def check():
        if notified:
            raise KeyboardInterrupt
    signals = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
    old = {sig: signal.signal(sig, remember) for sig in signals}
    try:
        check()
        yield check
        check()
    finally:
        for sig, handler in old.items():
            signal.signal(sig, handler)


def sysread(path, binary=False):
    with open(path, 'rb' if binary else 'r') as f:
        return f.read(65536).rstrip(b'\n' if binary else '\n')


def node(path, sysfs):
    st = os.lstat(path)
    if (not stat.S_ISBLK(st.st_mode) or
            sysread(sysfs + '/dev') != '%d:%d' % (os.major(st.st_rdev), os.minor(st.st_rdev))):
        blocked('loop_node_mismatch')
    return st.st_rdev


def loop_inode(disk, base):
    number = node(disk, base)
    try:
        fd = os.open(disk, os.O_NOFOLLOW | os.O_RDONLY | os.O_NONBLOCK)
    except OSError as e:
        if e.errno == errno.ENXIO:
            return None
        raise
    try:
        if os.fstat(fd).st_rdev != number:
            blocked('loop_node_changed')
        status = bytearray(232)  # struct loop_info64, LOOP_GET_STATUS64
        try:
            fcntl.ioctl(fd, 0x4c05, status, True)
        except OSError as e:
            if e.errno == errno.ENXIO:
                return None
            raise
        dev, ino = struct.unpack_from('=QQ', status)
        return dev, ino
    finally:
        os.close(fd)


def loop_base(disk):
    if not re.fullmatch(r'/dev/loop[0-9]+', disk):
        raise OSError('unexpected_loop_name')
    return '/sys/class/block/' + os.path.basename(disk)


def release(tool, disk, base, expected):
    # Do not detach a reassigned slot. Wait for deferred kernel cleanup.
    if loop_inode(disk, base) != expected:
        raise OSError('private_loop_cleanup_unverified')
    command([tool, '--detach', disk])
    for _ in range(50):
        if loop_inode(disk, base) != expected:
            return
        time.sleep(0.1)
    raise OSError('private_loop_still_attached')


@contextlib.contextmanager
def own_loop(tool, fd, path):
    st = os.fstat(fd)
    expected = (st.st_dev, st.st_ino)
    try:
        disk = command([tool, '--find', '--show', '--partscan', '/proc/self/fd/%d' % fd], pass_fds=(fd,)).strip()
        base = loop_base(disk)
    except (OSError, subprocess.SubprocessError):
        # If attach completed without returning its name, look up only this
        # private backing and still require an inode match before releasing it.
        attached = command([tool, '--list', '--associated', path, '--noheadings', '--output', 'NAME']).split()
        for candidate in attached:
            release(tool, candidate, loop_base(candidate), expected)
        raise
    def owned():
        if loop_inode(disk, base) != expected or not os.path.samefile(path, os.fsdecode(sysread(base + '/loop/backing_file', True))):
            raise OSError('private_loop_identity_changed')
    try:
        owned()
        if (int(sysread(base + '/size')) * 512 != st.st_size or
                int(sysread(base + '/queue/logical_block_size')) != 512):
            blocked('private_loop_geometry_mismatch')
        yield disk, base, owned
    finally:
        release(tool, disk, base, expected)


def child_node(disk, base, part):
    path = '%sp%d' % (disk, part['index'])
    child = os.path.join(base, os.path.basename(path))
    for _ in range(50):
        if os.path.exists(path) and os.path.exists(child + '/partition'):
            break
        time.sleep(0.1)
    if (int(sysread(child + '/partition')) != part['index'] or
            int(sysread(child + '/start')) != part['start'] or
            int(sysread(child + '/size')) != part['sectors']):
        blocked('loop_partition_geometry_mismatch')
    node(path, child)
    for kind in ('holders', 'slaves'):
        p = child + '/' + kind
        if os.path.exists(p) and os.listdir(p):
            blocked('loop_partition_busy')
    return path


def mounted_at(path):
    # Work paths may contain spaces; mountinfo uses octal escaping.
    encoded = os.fsencode(path)
    with open('/proc/self/mountinfo', 'rb') as f:
        return any(re.sub(rb'\\([0-7]{3})', lambda m: bytes([int(m[1], 8)]), line.split()[4]) == encoded for line in f)


@contextlib.contextmanager
def mounted(tools, child, target, fs, size, readonly=False):
    dev = os.stat(child).st_rdev
    if mounted_at(target):
        blocked('mountpoint_already_used')
    options = 'nosuid,nodev,noexec' + (',ro' if readonly else '')
    try:
        command([tools['mount'], '--internal-only', '-t', fs, '-o', options, child, target], size)
        if not mounted_at(target) or os.stat(target).st_dev != dev:
            blocked('private_mount_identity_mismatch')
        yield
    finally:
        if mounted_at(target):
            if os.stat(target).st_dev != dev:
                raise OSError('private_mount_cleanup_unverified')
            command([tools['umount'], '--internal-only', target], size)
            if mounted_at(target):
                raise OSError('private_mount_still_active')


def fs_type(tools, child, allowed):
    kind = command([tools['blkid'], '-p', '-s', 'TYPE', '-o', 'value', child]).strip()
    if kind not in allowed:
        blocked('incompatible_filesystem:' + kind)
    return kind


def fresh(path):
    if os.path.lexists(path):
        blocked('loader_path_already_exists:' + os.path.basename(path))


def directory(path):
    if not os.path.lexists(path):
        os.mkdir(path)
    elif not stat.S_ISDIR(os.lstat(path).st_mode):
        blocked('unsafe_loader_directory:' + os.path.basename(path))


def check_file(path, magic=b''):
    common.sin_enlaces(path)
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size <= len(magic) or os.read(fd, len(magic)) != magic:
            raise OSError('invalid_boot_artifact:' + os.path.basename(path))
    finally:
        os.close(fd)


def artifacts(root, relative):
    for name in relative:
        magic = b'MZ' if name.endswith('.EFI') else b'\x7fELF' if name.endswith('normal.mod') else b''
        check_file(os.path.join(root, name), magic)


@contextlib.contextmanager
def mountpoint():
    path = tempfile.mkdtemp(prefix='forja-boot-mount-')
    try:
        yield path
    finally:
        # Never recursively clean a path that might still be a mount.
        os.rmdir(path)


def prepare(args, fd, path, table, tools, blobs, mbr, check, target, efi):
    size = os.fstat(fd).st_size
    boot, esp, allowed = geometry(args, table, 512)
    guards = guard_ranges(fd, size, allowed)
    if (mbr is not None or args.cargador.startswith('grub')) and any(images.read_at(fd, 0, 440)):
        blocked('mbr_already_owned')
    files, efi_files = [], []
    with own_loop(tools['losetup'], fd, path) as (disk, base, owned):
        check()
        child = child_node(disk, base, boot)
        grub = args.cargador.startswith('grub')
        syslinux = args.cargador == 'syslinux'
        kind = fs_type(tools, child, ('vfat',) if syslinux else
                       (('ext2', 'ext3', 'ext4', 'vfat') if grub else ('ext2', 'ext3', 'ext4')))
        esp_child = child_node(disk, base, esp) if esp else None
        if esp_child:
            fs_type(tools, esp_child, ('vfat',))
        if syslinux:
            with mounted(tools, child, target, kind, size, readonly=True):
                for name in ['ldlinux.sys', 'ldlinux.c32'] + list(blobs):
                    fresh(os.path.join(target, name))
            owned()
            check()
            command(next(installer(args.cargador, tools, disk, child, target)), size)
        with contextlib.ExitStack() as mounts:
            owned()
            mounts.enter_context(mounted(tools, child, target, kind, size))
            if esp_child:
                mounts.enter_context(mounted(tools, esp_child, efi, 'vfat', size))
                directory(os.path.join(efi, 'EFI'))
                fresh(os.path.join(efi, 'EFI', 'BOOT'))
                efi_files.append('EFI/BOOT/BOOTX64.EFI')
            bootdir = target
            if grub:
                bootdir = os.path.join(target, 'boot')
                directory(bootdir)
                fresh(os.path.join(bootdir, 'grub'))
                files += ['boot/grub/i386-pc/normal.mod', 'boot/grub/i386-pc/core.img']
                if esp_child:
                    files += ['boot/grub/x86_64-efi/normal.mod']
            elif not syslinux:
                bootdir = os.path.join(target, 'forja-extlinux')
                fresh(bootdir)
                os.mkdir(bootdir)
            if not syslinux:
                for argv in installer(args.cargador, tools, disk, child, bootdir, efi if esp_child else None):
                    owned()
                    check()
                    command(argv, size)
            if not grub:
                prefix = '' if syslinux else 'forja-extlinux/'
                files += [prefix + 'ldlinux.sys', prefix + 'ldlinux.c32']
                for name, blob in blobs.items():
                    with open(os.path.join(bootdir, name), 'xb') as f:
                        f.write(blob)
                        f.flush()
                        os.fsync(f.fileno())
                    files.append(prefix + name)
        owned()
        check()
        # Reopen the files after unmount, before accepting the prepared image.
        with mounted(tools, child, target, kind, size, readonly=True):
            artifacts(target, files)
        if esp_child:
            with mounted(tools, esp_child, efi, 'vfat', size, readonly=True):
                artifacts(efi, efi_files)
    check()
    if mbr is not None:
        images.write_at(fd, mbr, 0)
    if not args.cargador.startswith('grub'):
        vbr = images.read_at(fd, boot['start'] * 512, 512)
        if vbr[510:] != b'\x55\xaa':
            raise OSError('invalid_partition_boot_signature')
    if mbr is not None or args.cargador.startswith('grub'):
        if not any(images.read_at(fd, 0, 440)):
            raise OSError('empty_mbr_boot_code')
    if images.design(fd, size, 512) != table or any(images.digest(fd, s, n) != h for s, n, h in guards):
        raise OSError('boot_install_modified_outside_allowed_ranges')
    if efi_files:
        files += ['ESP:' + name for name in efi_files]
    return dict(loader=args.cargador, partition=args.particion, esp=args.esp,
                files=files, writes_mbr=bool(mbr or args.cargador.startswith('grub')))


class Parser(argparse.ArgumentParser):
    def format_help(self):
        return t('boot.help', 'Uso: instalar --imagen IMAGEN --particion N --cargador grub-bios|grub-dual|syslinux|extlinux [--esp N] [--modulo ARCHIVO] [--mbr] [--dry-run] [--json]') + '\n'

    def error(self, message):
        self.exit(2, self.format_help())


def main(argv=None):
    p = Parser(allow_abbrev=False)
    p.add_argument('modo', choices=('instalar',))
    p.add_argument('--imagen', required=True)
    p.add_argument('--particion', type=int, required=True)
    p.add_argument('--cargador', choices=('grub-bios', 'grub-dual', 'syslinux', 'extlinux'), required=True)
    p.add_argument('--esp', type=int)
    p.add_argument('--modulo', action='append', default=[])
    p.add_argument('--mbr', action='store_true')
    p.add_argument('--dry-run', action='store_true')
    p.add_argument('--json', action='store_true')
    args = p.parse_args(argv)

    def work():
        if (args.particion <= 0 or (args.esp is not None and args.esp <= 0) or
                (args.esp is not None) != (args.cargador == 'grub-dual') or
                ((args.mbr or args.modulo) and args.cargador.startswith('grub'))):
            blocked('invalid_loader_options')
        args.ruta, before = images.metadata(args.imagen)
        if not args.ruta.isprintable():
            blocked('invalid_image_path')
        size = before.st_size
        if size < 3 * 512 or size % 512:
            blocked('invalid_512_byte_image_geometry')
        if args.dry_run:
            name = 'grub-install' if args.cargador.startswith('grub') else args.cargador
            argv = list(installer(args.cargador, {name: name}, 'LOOP', 'PART', 'BOOT', 'ESP' if args.esp else None))
            actions = t('boot.plan', 'Copia privada; losetup --find --show --partscan; validar tabla y FS; partición {part}, ESP {esp}, MBR opcional {mbr}; {argv}; verificar y desmontar antes de insertar.',
                        part=args.particion, esp=args.esp, mbr=int(args.mbr), argv=json.dumps(argv))
            return common.plan(args, args.ruta, size, actions)
        tools = dependencies(args)
        if os.geteuid() != 0:
            blocked('root_required_in_trusted_vm')
        print(t('boot.trust', 'Monta solo imágenes de confianza; usa una VM aislada para el banco.'), file=sys.stderr)
        images.consent('INSTALAR', args.ruta, size, destructive=True, exact=True)
        with interrupts() as check:
            namespace()
            blobs, mbr = modules(args)
            with images.opened(args.ruta, before, write=True) as original:
                table = images.design(original, size, 512)
                geometry(args, table, 512)
                def stage(fd, path):
                    with mountpoint() as target, mountpoint() as efi:
                        report = prepare(args, fd, path, table, tools, blobs, mbr, check, target, efi)
                    check()
                    return report
                rc = images.mutate(args, original, before, 0, size, stage)
        common.salida(args, args.result)
        return rc
    return common.main_seguro(work)


if __name__ == '__main__':
    sys.exit(main())
