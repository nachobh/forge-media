#!/usr/bin/env python3
"""M3: bounded image-only formatting, partition copies and BPB-only patches.

No loops, mounts, arbitrary boot code, or physical-device writes. Mutations are
prepared in a private bounded file before any byte of the image is written.
"""
import argparse
import contextlib
import fcntl
import hashlib
import json
import os
import re
import signal
import stat
import struct
import subprocess
import sys
import tempfile

import extras_comun as common
from extras_seguridad import confirmar_frase
from i18n import t

CHUNK = common.CHUNK


def metadata(path):
    path = common.sin_enlaces(path)
    try:
        st = os.lstat(path)
    except OSError:
        common.fallo('regular_image_required')
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        common.fallo('regular_image_without_hardlinks_required')
    return path, st


def signature(st):
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_nlink)


def stable(fd, path, expected, modified=False):
    common.sin_enlaces(path)
    a, b = os.fstat(fd), os.lstat(path)
    if (not stat.S_ISREG(a.st_mode) or a.st_nlink != 1 or
            signature(a) != signature(b) or
            (signature(a)[:3] != expected[:3] if modified else signature(a) != expected)):
        common.fallo('image_changed')


def unattached(path, expected):
    """Reject loop-backed images, even if the loop is currently unmounted.

    This is metadata-only and never detaches resources. Unknown backing paths
    fail closed: the host may be in a different mount namespace.
    """
    root = '/sys/class/block'
    if not os.path.isdir(root):
        common.fallo('loop_graph_unavailable')
    for name in os.listdir(root):
        if not re.fullmatch(r'loop[0-9]+', name):
            continue
        backing = os.path.join(root, name, 'loop', 'backing_file')
        try:
            with open(backing) as f:
                value = f.read(65537).strip()
        except FileNotFoundError:
            continue  # Unbound loop nodes have no loop/backing_file.
        if not value or len(value) > 65536:
            common.fallo('loop_graph_incomplete')
        try:
            st = os.stat('/' + value.lstrip('/'))
        except OSError:
            # Deleted/namespace-hidden backing paths do not identify their inode.
            # Query kernel metadata for this loop, never infer from a pathname.
            binary = common.disponible('losetup')
            if not binary:
                common.fallo('loop_graph_incomplete')
            result = run_tool([binary, '--json', '--list', '--output', 'BACK-INO,BACK-MAJ:MIN', '/dev/' + name])
            try:
                row = json.loads(result.stdout)['loopdevices'][0]
                ino = int(row['back-ino'])
                major, minor = (int(n) for n in row['back-maj:min'].split(':'))
                if result.returncode or ino <= 0:
                    raise ValueError('unknown_backing_inode')
            except (ValueError, KeyError, IndexError, TypeError):
                common.fallo('loop_graph_incomplete')
            if (os.makedev(major, minor), ino) == expected[:2]:
                common.fallo('image_attached_to_loop')
            continue
        if (st.st_dev, st.st_ino) == expected[:2]:
            common.fallo('image_attached_to_loop')


@contextlib.contextmanager
def opened(path, before, write=False):
    unattached(path, signature(before))
    fd = os.open(path, (os.O_RDWR if write else os.O_RDONLY) | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        fcntl.flock(fd, (fcntl.LOCK_EX if write else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        stable(fd, path, signature(before))
        yield fd
        stable(fd, path, signature(before), modified=write)
        unattached(path, signature(before))
    finally:
        os.close(fd)


def consent(action, path, size, destructive=False, exact=False):
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        common.fallo('tty_required')
    phrase = '%s %s %d' % (action, os.path.basename(path), size)
    print(t('m3.consent', 'Autoriza {path} ({size} bytes): escribe {phrase}',
            path=path, size=size, phrase=phrase), file=sys.stderr)
    answer = sys.stdin.readline().rstrip('\n')
    if (exact and answer != phrase) or not confirmar_frase(action, os.path.basename(path), size, answer):
        common.fallo('confirmation')
    if destructive:
        print(t('m3.loss', 'PELIGRO: se perderán datos. Escribe VACIO o RESPALDO externo verificado.'), file=sys.stderr)
        if sys.stdin.readline().rstrip('\n') not in ('VACIO', 'RESPALDO'):
            common.fallo('backup_or_empty_required')


def read_at(fd, offset, n):
    b = os.pread(fd, n, offset)
    if len(b) != n:
        raise OSError('short_read')
    return b


def digest(fd, offset, length):
    h = hashlib.sha256()
    for pos in range(0, length, CHUNK):
        h.update(read_at(fd, offset + pos, min(CHUNK, length - pos)))
    return h.hexdigest()


def write_at(fd, data, offset):
    while data:
        n = os.pwrite(fd, data, offset)
        if n <= 0:
            raise OSError('short_write')
        offset += n
        data = data[n:]


def copy_range(source, target, offset, length, destination=0):
    for pos in range(0, length, CHUNK):
        write_at(target, read_at(source, offset + pos, min(CHUNK, length - pos)), destination + pos)
    os.fsync(target)


def design(fd, size, sector):
    from extras_tablas import disenar_tabla
    with os.fdopen(os.dup(fd), 'rb') as f:
        f.seek(0)
        data = disenar_tabla(f, size, sector)
    return data


def extent(fd, size, sector, number=None, start=None, length=None):
    if number is not None:
        data = design(fd, size, sector)
        if data['errors']:
            common.fallo('invalid_partition_table:' + ','.join(data['errors']))
        matches = [p for p in data['partitions'] if p['index'] == number]
        if len(matches) != 1:
            common.fallo('partition_not_found')
        p = matches[0]
        if p['type'].lower() in ('05', '0f', '85', 'ee', '5', 'f'):
            common.fallo('container_not_filesystem')
        start, length = p['start'] * sector, p['sectors'] * sector
    if (start is None or length is None or start < 0 or length <= 0 or
            start % sector or length % sector or start + length > size):
        common.fallo('invalid_partition_extent')
    return start, length


def bpb(raw, length, sector):
    """Validate geometry and an existing jump; never synthesize executable code."""
    if len(raw) < 512 or raw[510:512] != b'\x55\xaa':
        common.fallo('vbr_signature')
    if any(c < 32 or c > 126 for c in raw[3:11]):
        common.fallo('vbr_oem')
    bps = struct.unpack_from('<H', raw, 11)[0]
    spc, fats = raw[13], raw[16]
    reserved, roots, total16, fats16 = (struct.unpack_from('<H', raw, n)[0] for n in (14, 17, 19, 22))
    total32, hidden = (struct.unpack_from('<I', raw, n)[0] for n in (32, 28))
    total = total16 or total32
    fat32 = roots == 0 and fats16 == 0
    fatsz = struct.unpack_from('<I', raw, 36)[0] if fat32 else fats16
    header = 90 if fat32 else 62
    jump = 2 + raw[1] if raw[0] == 0xeb and raw[2] == 0x90 else (3 + struct.unpack_from('<h', raw, 1)[0] if raw[0] == 0xe9 else -1)
    if (not header <= jump < 510 or bps != sector or
            spc not in (1, 2, 4, 8, 16, 32, 64, 128) or
            not reserved or fats not in (1, 2) or not fatsz or
            not total or (total16 and total32) or total * sector > length):
        common.fallo('vbr_bpb')
    overhead = reserved + fats * fatsz + (roots * 32 + sector - 1) // sector
    clusters = (total - overhead) // spc
    kind = 'fat12' if clusters < 4085 else ('fat16' if clusters < 65525 else 'fat32')
    entry_bits = 32 if fat32 else (12 if kind == 'fat12' else 16)
    if (clusters <= 0 or (kind == 'fat32') != fat32 or
            (clusters + 2) * entry_bits > fatsz * sector * 8 or
            (not fat32 and not roots)):
        common.fallo('vbr_fat_geometry')
    backup = None
    if fat32:
        root = struct.unpack_from('<I', raw, 44)[0]
        back, info = (struct.unpack_from('<H', raw, n)[0] for n in (50, 48))
        if not 2 <= root < clusters + 2 or (info not in (0, 0xffff) and info >= reserved):
            common.fallo('vbr_fat32_geometry')
        if back not in (0, 0xffff):
            if back >= reserved:
                common.fallo('vbr_backup_bounds')
            backup = back
    return dict(kind=kind, hidden=hidden, total=total, backup=backup, oem=raw[3:11].decode('ascii'))


def patch_vbr(raw, length, sector, offset, preimage, hidden=None, total=None, profile=None):
    if not re.fullmatch('[0-9a-fA-F]{64}', preimage or ''):
        common.fallo('preimage_sha256_required')
    if hashlib.sha256(raw).hexdigest() != preimage.lower():
        common.fallo('vbr_preimage_mismatch')
    info = bpb(raw, length, sector)
    new = bytearray(raw)
    allowed = set()
    if profile:
        if info['kind'] == 'fat32':
            common.fallo('legacy_profile_requires_fat12_or_fat16')
        new[3:11] = b'MSDOS5.0' if profile == 'win311' else b'MSWIN4.0'
        allowed.update(range(3, 11))
    if hidden is not None:
        if not 0 <= hidden <= 0xffffffff or hidden != offset // sector:
            common.fallo('hidden_sectors_destination_mismatch')
        struct.pack_into('<I', new, 28, hidden)
        allowed.update(range(28, 32))
    if total is not None:
        if not 0 < total <= 0xffffffff:
            common.fallo('invalid_total_sectors')
        use16 = total <= 0xffff and info['kind'] != 'fat32'
        struct.pack_into('<H', new, 19, total if use16 else 0)
        struct.pack_into('<I', new, 32, 0 if use16 else total)
        allowed.update(range(19, 21))
        allowed.update(range(32, 36))
    diff = [i for i in range(len(raw)) if raw[i] != new[i]]
    if not set(diff) <= allowed:
        common.fallo('vbr_forbidden_diff')
    after = bpb(bytes(new), length, sector)
    if after['hidden'] != offset // sector:
        common.fallo('hidden_sectors_destination_mismatch')
    return bytes(new), diff


def run_tool(argv, size=0, pass_fds=()):
    return subprocess.run(argv, pass_fds=pass_fds, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, env=dict(os.environ, LC_ALL='C', PATH=common.PATH),
                          timeout=120 + size // (256 * 1024))


def require(name):
    binary = common.disponible(name)
    if not binary:
        print(t('m3.missing', 'Falta {tool}; instala la herramienta antes de ejecutar.', tool=name), file=sys.stderr)
        common.fallo('missing_tool:' + name)
    return binary


def mutate(args, fd, before, start, length, prepare):
    """Keep the verified original fd pinned; only reinsert the verified extent."""
    size = before.st_size
    prefix, suffix = digest(fd, 0, start), digest(fd, start + length, size - start - length)
    original = digest(fd, start, length)
    with tempfile.TemporaryDirectory(prefix='forja-m3-') as work:
        os.chmod(work, 0o700)
        path = os.path.join(work, 'partition.raw')
        tmp = os.open(path, os.O_CREAT | os.O_EXCL | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            os.ftruncate(tmp, length)
            copy_range(fd, tmp, start, length)
            report = prepare(tmp, path)
            if os.fstat(tmp).st_size != length or os.stat(path).st_ino != os.fstat(tmp).st_ino:
                common.fallo('private_partition_changed')
            os.fsync(tmp)
            expected = digest(tmp, 0, length)
            stable(fd, args.ruta, signature(before))
            unattached(args.ruta, signature(before))
            # Detect concurrent writes even when a writer restored timestamps.
            if (digest(fd, start, length) != original or digest(fd, 0, start) != prefix or
                    digest(fd, start + length, size - start - length) != suffix):
                common.fallo('concurrent_image_change')
            copy_range(tmp, fd, 0, length, start)
            stable(fd, args.ruta, signature(before), modified=True)
            if (digest(fd, start, length) != expected or digest(fd, 0, start) != prefix or
                    digest(fd, start + length, size - start - length) != suffix):
                raise OSError('write_reread_mismatch')
            report.update(schema=1, mode=args.modo, verified=True, start_bytes=start,
                          bytes=length, sha256=expected, prefix_sha256=prefix, suffix_sha256=suffix)
            args.result = report
            return 0
        finally:
            os.close(tmp)


def format_partition(args, fd, before, start, length):
    name = 'mkfs.fat' if args.formato == 'fat32' else 'mkfs.ext4'
    binary = require(name)
    checker = require('fsck.fat' if args.formato == 'fat32' else 'e2fsck')
    probe = require('blkid')
    def prepare(tmp, path):
        # A fresh bounded file, never the image path and never a block device.
        os.ftruncate(tmp, 0)
        os.ftruncate(tmp, length)
        options = ['-F', '32', '-S', str(args.sector), '-h', str(start // args.sector)] if args.formato == 'fat32' else (['-F', '-b', '4096'] if args.sector == 4096 else ['-F'])
        if args.formato == 'ext2':
            options += ['-t', 'ext2']
        if run_tool([binary] + options + [path], length).returncode:
            raise OSError('mkfs_failed')
        check = [checker, '-n', path] if args.formato == 'fat32' else [checker, '-f', '-n', path]
        if run_tool(check, length).returncode:
            raise OSError('filesystem_verification_failed')
        if args.formato == 'fat32':
            info = bpb(read_at(tmp, 0, args.sector), length, args.sector)
            if info['kind'] != 'fat32' or info['hidden'] != start // args.sector:
                common.fallo('formatted_bpb_mismatch')
            uuid = None
        else:
            sb = read_at(tmp, 1024, 1024)
            blocks = struct.unpack_from('<I', sb, 4)[0]
            log = struct.unpack_from('<I', sb, 24)[0]
            incompat = struct.unpack_from('<I', sb, 96)[0]
            if incompat & 0x80:
                blocks |= struct.unpack_from('<I', sb, 336)[0] << 32
            if sb[56:58] != b'\x53\xef' or log > 6 or (1024 << log) < args.sector or blocks * (1024 << log) > length:
                common.fallo('ext_superblock_bounds')
            uuid = sb[104:120].hex()
        probed = run_tool([probe, '-p', '-o', 'export', path], length)
        fields = dict(line.split('=', 1) for line in probed.stdout.decode('utf-8').splitlines() if '=' in line)
        if probed.returncode or fields.get('TYPE') != ('vfat' if args.formato == 'fat32' else args.formato):
            common.fallo('blkid_filesystem_mismatch')
        if uuid is not None and fields.get('UUID', '').replace('-', '').lower() != uuid:
            common.fallo('blkid_uuid_mismatch')
        return dict(format=args.formato, filesystem_uuid=uuid)
    return mutate(args, fd, before, start, length, prepare)


def extract(args, fd, start, length):
    binary = require('dd')
    out = common.proteger_salida(args.salida, args.ruta)
    target = os.open(out, os.O_CREAT | os.O_EXCL | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        r = run_tool([binary, 'if=/proc/self/fd/%d' % fd, 'of=/proc/self/fd/%d' % target,
                      'bs=%d' % args.sector, 'skip=%d' % (start // args.sector),
                      'count=%d' % (length // args.sector)], length, (fd, target))
        os.fsync(target)
        expected = digest(fd, start, length)
        if r.returncode or os.fstat(target).st_size != length or digest(target, 0, length) != expected:
            raise OSError('extraction_verification_failed')
        stable(target, out, signature(os.fstat(target)))
        args.result = dict(schema=1, mode=args.modo, verified=True, bytes=length,
                           sha256=expected, output=out)
        return 0
    finally:
        os.close(target)


def import_partition(args, fd, before, start, length):
    source, srcst = metadata(args.source)
    if (srcst.st_dev, srcst.st_ino) == (before.st_dev, before.st_ino):
        common.fallo('source_destination_alias')
    consent('IMPORTAR', source, srcst.st_size)
    with opened(source, srcst) as src:
        srcstart, srclen = extent(src, srcst.st_size, args.sector, args.origen_particion) if args.origen_particion else (0, srcst.st_size)
        if srclen > length or srclen <= 0 or srclen % args.sector:
            common.fallo('import_size_mismatch')
        raw = read_at(src, srcstart, args.sector)
        looks_fat = raw[54:62].startswith(b'FAT') or raw[82:90].startswith(b'FAT') or struct.unpack_from('<H', raw, 11)[0] in (512, 4096)
        patched, diff, info = None, [], None
        if looks_fat:
            info = bpb(raw, srclen, args.sector)
            if args.origen_particion and info['hidden'] != srcstart // args.sector:
                common.fallo('import_source_hidden_sectors_mismatch')
            if args.ajustar_bpb:
                patched, diff = patch_vbr(raw, srclen, args.sector, start, args.preimagen,
                                           hidden=start // args.sector)
            elif info['hidden'] != start // args.sector:
                common.fallo('import_hidden_sectors_mismatch_patch_separately')
        elif args.ajustar_bpb:
            common.fallo('import_bpb_requires_fat')
        def prepare(tmp, path):
            copy_range(src, tmp, srcstart, srclen)
            stable(src, source, signature(srcst))
            if digest(tmp, 0, srclen) != digest(src, srcstart, srclen):
                raise OSError('import_copy_mismatch')
            if patched is not None and info is not None:
                if info['backup'] is not None:
                    off = info['backup'] * args.sector
                    if read_at(tmp, off, args.sector) != raw:
                        common.fallo('vbr_backup_mismatch')
                    write_at(tmp, patched, off)
                write_at(tmp, patched, 0)
            return dict(source=source, source_start_bytes=srcstart, source_bytes=srclen,
                        diff_offsets=diff)
        return mutate(args, fd, before, start, length, prepare)


def vbr(args, fd, before, start, length):
    raw = read_at(fd, start, args.sector)
    try:
        info = bpb(raw, length, args.sector)
    except common.Bloqueo as error:
        if args.action != 'leer':
            raise
        args.result = dict(schema=1, mode='vbr', verified=False, reason=str(error),
                           sha256=hashlib.sha256(raw).hexdigest(), bytes=args.sector)
        return 1
    if args.action == 'leer':
        if args.salida:
            # The extraction is exactly one logical sector, not the partition.
            return extract(args, fd, start, args.sector)
        args.result = dict(schema=1, mode='vbr', verified=True, bpb=info,
                           sha256=hashlib.sha256(raw).hexdigest(), bytes=args.sector)
        return 0
    patched, diff = patch_vbr(raw, length, args.sector, start, args.preimagen,
                              args.ocultos, args.totales, args.perfil)
    def prepare(tmp, path):
        write_at(tmp, patched, 0)
        if info['backup'] is not None:
            off = info['backup'] * args.sector
            if read_at(tmp, off, args.sector) != raw:
                common.fallo('vbr_backup_mismatch')
            write_at(tmp, patched, off)
        if read_at(tmp, 0, args.sector) != patched:
            raise OSError('vbr_patch_reread_failed')
        return dict(diff_offsets=diff, preimage_sha256=args.preimagen.lower(), bpb=bpb(patched, length, args.sector))
    return mutate(args, fd, before, start, length, prepare)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('modo', choices=('disenar', 'formatear', 'imagen', 'importar', 'vbr'))
    p.add_argument('operands', nargs='*')
    common.parser_destino(p)
    p.add_argument('--sector-fisico', type=int, choices=(512, 4096))
    p.add_argument('--formato', choices=('fat32', 'ext2', 'ext4'))
    p.add_argument('--particion', type=int)
    p.add_argument('--desde', type=int)
    p.add_argument('--bytes', type=int)
    p.add_argument('--extraer', type=int)
    p.add_argument('--importar', nargs=2, metavar=('N', 'SOURCE'))
    p.add_argument('--origen-particion', type=int)
    p.add_argument('--ajustar-bpb', action='store_true')
    p.add_argument('--salida')
    p.add_argument('--ocultos', type=int)
    p.add_argument('--totales', type=int)
    p.add_argument('--perfil', choices=('win95', 'win311'))
    p.add_argument('--preimagen')
    args = p.parse_args(argv)
    def run():
        if args.dispositivo:
            if args.modo != 'disenar':
                common.fallo('m3_regular_images_only_never_metal')
            path, size = common.destino(args)
            if args.dry_run:
                return common.plan(args, path, size, 'stdlib MBR/EBR/GPT CRC; sfdisk declarative')
            with common.abrir(args) as stream:
                from extras_tablas import disenar_tabla
                data = disenar_tabla(stream, size, args.sector)
            st = os.stat(path)
            physical_path = '/sys/dev/block/%d:%d/queue/physical_block_size' % (os.major(st.st_rdev), os.minor(st.st_rdev))
            with open(physical_path) as meta:
                data['physical_sector'] = int(meta.read())
            if args.json:
                common.salida(args, data)
            else:
                print(data['script'])
                if data['errors']:
                    print(json.dumps(data['details'], sort_keys=True), file=sys.stderr)
            return 3 if 'table_read_error' in data['errors'] else (1 if data['errors'] else 0)
        args.ruta, before = metadata(args.imagen)
        size = before.st_size
        if args.sector_fisico is not None and (args.modo != 'disenar' or args.sector_fisico < args.sector):
            common.fallo('invalid_physical_sector')
        if size < args.sector or size % args.sector:
            common.fallo('invalid_image_size')
        args.action, args.source = None, None
        if args.modo == 'vbr':
            if args.operands not in (['leer'], ['escribir'], []):
                common.fallo('vbr_action_required')
            args.action = args.operands[0] if args.operands else 'leer'
        elif args.modo == 'importar' and len(args.operands) == 1:
            args.source = args.operands[0]
        elif args.operands:
            common.fallo('unexpected_operands')
        if args.importar:
            if args.modo not in ('imagen', 'importar') or args.source or args.extraer or args.particion:
                common.fallo('import_options')
            try:
                args.particion = int(args.importar[0])
            except ValueError:
                common.fallo('invalid_partition_number')
            args.source = args.importar[1]
        if args.extraer is not None:
            if args.modo != 'imagen' or args.particion is not None:
                common.fallo('extract_options')
            args.particion = args.extraer
        writing = args.modo == 'formatear' or args.source is not None or args.action == 'escribir'
        if args.modo == 'formatear' and not args.formato:
            common.fallo('format_required')
        if args.modo in ('imagen', 'importar') and not (args.source or args.extraer):
            common.fallo('import_or_extract_required')
        if args.extraer and not args.salida:
            common.fallo('output_required')
        if args.modo != 'formatear' and args.formato:
            common.fallo('unexpected_format')
        patch_options = args.ocultos is not None or args.totales is not None or args.perfil is not None
        if args.ajustar_bpb and (not args.source or not re.fullmatch('[0-9a-fA-F]{64}', args.preimagen or '')):
            common.fallo('import_bpb_requires_preimage')
        if (patch_options or (args.preimagen and not args.ajustar_bpb)) and args.action != 'escribir':
            common.fallo('patch_options_require_vbr_write')
        if args.action == 'escribir' and (not patch_options or not re.fullmatch('[0-9a-fA-F]{64}', args.preimagen or '')):
            common.fallo('explicit_patch_and_preimage_required')
        if args.salida and (writing or args.modo == 'disenar'):
            common.fallo('unexpected_output')
        if args.origen_particion is not None and (not args.source or args.origen_particion <= 0):
            common.fallo('invalid_source_partition')
        if args.modo != 'disenar':
            if args.particion is not None:
                if args.particion <= 0 or args.desde is not None or args.bytes is not None:
                    common.fallo('partition_or_explicit_range_required')
            else:
                if args.modo in ('imagen', 'importar') or args.desde is None:
                    common.fallo('partition_or_explicit_range_required')
                if args.bytes is None and args.modo == 'vbr':
                    # No unbounded guesses: the image tail is the explicit limit.
                    args.bytes = size - args.desde
                extent(None, size, args.sector, start=args.desde, length=args.bytes)
        elif any(v is not None for v in (args.particion, args.desde, args.bytes, args.extraer)):
            common.fallo('design_options')
        if args.source:
            source, srcst = metadata(args.source)
            if (srcst.st_dev, srcst.st_ino) == (before.st_dev, before.st_ino):
                common.fallo('source_destination_alias')
        if args.salida:
            common.proteger_salida(args.salida, args.ruta)
        if args.dry_run:
            data = dict(schema=1, mode=args.modo, plan_only=True, path=args.ruta, bytes=size,
                        partition=args.particion, start_bytes=args.desde, length_bytes=args.bytes,
                        format=args.formato, source=args.source,
                        actions=['validate_table_and_bounds', 'private_bounded_copy', 'verify_hashes_and_reread'] if writing else ['read_table', 'bounded_read', 'verify_sha256'],
                        requirements=['regular_image', 'tty', 'backup_or_empty'] if writing else ['regular_image', 'tty'],
                        pending=['partition_geometry', 'content_validation', 'tool_availability'])
            if args.modo == 'formatear':
                options = ['-F', '-b', '4096'] if args.sector == 4096 else ['-F']
                data['argv'] = ([['mkfs.fat', '-F', '32', '-S', str(args.sector), '-h', 'START_LBA', 'PRIVATE_PARTITION'],
                                 ['fsck.fat', '-n', 'PRIVATE_PARTITION']] if args.formato == 'fat32' else
                                [['mkfs.' + args.formato] + options + ['PRIVATE_PARTITION'],
                                 ['e2fsck', '-f', '-n', 'PRIVATE_PARTITION']])
                if args.formato == 'ext2':
                    data['argv'][0] = ['mkfs.ext4'] + options + ['-t', 'ext2', 'PRIVATE_PARTITION']
                data['argv'].append(['blkid', '-p', '-o', 'export', 'PRIVATE_PARTITION'])
                data['requirements'] += (['mkfs.fat', 'fsck.fat'] if args.formato == 'fat32' else ['mkfs.ext4', 'e2fsck']) + ['blkid']
            elif args.salida:
                data['argv'] = [['dd', 'if=VERIFIED_SOURCE_FD', 'of=EXCLUSIVE_OUTPUT_FD',
                                 'bs=%d' % args.sector, 'skip=START_LBA', 'count=BOUNDED_SECTORS']]
                data['requirements'].append('dd')
            else:
                data['argv'] = []
            if args.action == 'escribir':
                data['patch'] = dict(preimage_sha256=args.preimagen, hidden_sectors=args.ocultos,
                                     total_sectors=args.totales, profile=args.perfil,
                                     allowed_offsets=['3:11 (profile)', '19:21,32:36 (totals)', '28:32 (hidden)'])
            if args.source:
                data['source_partition'] = args.origen_particion
                data['adjust_bpb'] = args.ajustar_bpb
                data['preimage_sha256'] = args.preimagen
            if args.json:
                common.salida(args, data)
            else:
                print('Plan: ' + t('m3.plan', 'Sin leer contenido ni crear temporales: {data}', data=json.dumps(data, sort_keys=True)))
            return 0
        action = 'FORMATEAR' if args.modo == 'formatear' else ('IMPORTAR' if args.source else ('VBR' if args.modo == 'vbr' else args.modo.upper()))
        consent(action, args.ruta, size, writing)
        with opened(args.ruta, before, writing) as fd:
            if args.modo == 'disenar':
                args.result = design(fd, size, args.sector)
                args.result['physical_sector'] = args.sector_fisico
                rc = 3 if 'table_read_error' in args.result['errors'] else (1 if args.result['errors'] else 0)
            else:
                start, length = extent(fd, size, args.sector, args.particion, args.desde, args.bytes)
                if args.modo == 'formatear':
                    rc = format_partition(args, fd, before, start, length)
                elif args.source:
                    rc = import_partition(args, fd, before, start, length)
                elif args.modo == 'vbr':
                    rc = vbr(args, fd, before, start, length)
                else:
                    rc = extract(args, fd, start, length)
        # Never publish a success before descriptor/path/loop final checks.
        if args.modo == 'disenar' and not args.json:
            print(args.result['script'])
            if args.result['errors']:
                print(json.dumps(args.result['details'], sort_keys=True), file=sys.stderr)
        else:
            common.salida(args, args.result)
        return rc
    if args.dry_run:
        return common.main_seguro(run)
    def interrupted(signum, frame):
        raise KeyboardInterrupt()
    previous = {}
    try:
        for sig in (signal.SIGTERM, signal.SIGHUP):
            previous[sig] = signal.signal(sig, interrupted)
        return common.main_seguro(run)
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


if __name__ == '__main__':
    sys.exit(main())
