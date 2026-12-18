#!/usr/bin/env python3
"""Map-backed rescue and unmounted FAT32 extraction. Never repairs originals."""
import argparse
import hashlib
import json
import os
import struct
import sys
from extras_comun import (CHUNK, abrir, destino, disponible, ejecutar, fallo,
                          main_seguro, parser_destino, plan, proteger_salida,
                          salida, sin_enlaces)
from extras_inspeccion import leer, sha
from i18n import t


def crear(path, size=0):
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    try:
        os.ftruncate(fd, size)
        os.fsync(fd)
    finally:
        os.close(fd)


def guardar(path, data):
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'w') as f:
        json.dump(data, f, sort_keys=True)
        f.flush()
        os.fsync(f.fileno())


def mapa_completo(path, size, parcial=False):
    if parcial and os.stat(path).st_size == 0:
        return True
    cursor = 0
    all_done = True
    with open(path) as f:
        for line in f:
            parts = line.split()
            if not parts or parts[0].startswith('#'):
                continue
            if len(parts) != 3:
                return False
            try:
                offset, length = int(parts[0], 0), int(parts[1], 0)
            except ValueError:
                # Current position/status/pass line, not an extent.
                if parts[1] in ('?', '*', '/', '-', '+'):
                    continue
                return False
            if offset != cursor or length <= 0 or parts[2] not in ('?', '*', '/', '-', '+'):
                return False
            all_done = all_done and parts[2] == '+'
            cursor += length
            if cursor > size:
                return False
    return cursor == size and (parcial or all_done)


def clonar(args, size):
    ddrescue, ddlog = disponible('ddrescue'), disponible('ddrescuelog')
    out = proteger_salida(args.salida, args.ruta, permitir=True)
    mapfile = proteger_salida(args.mapa, args.ruta, permitir=True)
    manifest = proteger_salida(mapfile + '.identity.json', args.ruta, permitir=True)
    if len(set((out, mapfile, manifest, args.ruta))) != 4:
        fallo('output_alias')
    existing = [os.path.exists(p) for p in (out, mapfile, manifest)]
    if any(existing) and not all(existing):
        fallo('resume_requires_image_map_identity')
    if args.dry_run:
        return plan(args, args.ruta, size,
                    'gddrescue: ddrescue --no-scrape --sparse --size=%d SOURCE %s %s; ddrescue -r3; ddrescuelog --done-status; SHA-256' % (size, out, mapfile))
    if not ddrescue or not ddlog:
        print(t('rescue.missing', 'Falta ddrescue/ddrescuelog; instala gddrescue'), file=sys.stderr)
        return 2
    identity = {'schema': 1, 'source': args.ruta, 'source_identity': list(args.identidad),
                'size': size, 'source_block_identity': args.huella, 'output': out, 'map': mapfile}
    if all(existing):
        with open(manifest) as f:
            saved = json.load(f)
        for k, v in identity.items():
            if saved.get(k) != v:
                fallo('resume_identity')
        for k, p in (('output_inode', out), ('map_inode', mapfile)):
            s = os.stat(p)
            if saved.get(k) != [s.st_dev, s.st_ino] or s.st_nlink != 1:
                fallo('resume_inode')
        if os.stat(out).st_size != size:
            fallo('resume_size')
        if not mapa_completo(mapfile, size, parcial=True):
            fallo('resume_map_range')
    else:
        crear(out, size)
        crear(mapfile)
        for k, p in (('output_inode', out), ('map_inode', mapfile)):
            s = os.stat(p)
            identity[k] = [s.st_dev, s.st_ino]
        guardar(manifest, identity)
    # Revalidate source before each phase; maps stay available after interruption.
    for options in (['--no-scrape', '--sparse'], ['-r3', '--sparse']):
        with abrir(args):
            result = ejecutar([ddrescue, '--quiet'] + options + ['--size=%d' % size, args.ruta, out, mapfile], size)
        if result.returncode not in (0, 1):
            salida(args, {'schema': 1, 'mode': 'clonar', 'complete': False, 'map': mapfile})
            return 3
        if mapa_completo(mapfile, size):
            break
    done = ejecutar([ddlog, '--done-status', mapfile], size)
    complete = done.returncode == 0 and mapa_completo(mapfile, size)
    data = {'schema': 1, 'mode': 'clonar', 'complete': complete, 'map': mapfile,
            'output': out, 'sha256': None, 'matches': None}
    if not complete:
        salida(args, data)
        return 3
    with abrir(args) as f:
        source_hash = sha(f, size)
    sin_enlaces(out)
    with open(out, 'rb') as f:
        clone_hash = sha(f, size)
    data.update({'sha256': clone_hash, 'source_sha256': source_hash,
                 'matches': source_hash == clone_hash})
    salida(args, data)
    return 0 if data['matches'] else 1


class FAT32:
    """Strict FAT-copy, allocation-chain, short-name and LFN verifier."""
    def __init__(self, f, size, offset=0):
        self.f, self.offset = f, offset
        b = leer(f, offset, 512)
        self.bps = struct.unpack_from('<H', b, 11)[0]
        self.spc = b[13]
        self.reserved = struct.unpack_from('<H', b, 14)[0]
        self.nfats = b[16]
        self.total = struct.unpack_from('<I', b, 32)[0]
        self.fatsz = struct.unpack_from('<I', b, 36)[0]
        self.root = struct.unpack_from('<I', b, 44)[0]
        backup = struct.unpack_from('<H', b, 50)[0]
        self.hidden = struct.unpack_from('<I', b, 28)[0]
        if (b[510:] != b'\x55\xaa' or self.bps not in (512, 4096) or
                self.spc not in (1, 2, 4, 8, 16, 32, 64, 128) or
                self.nfats != 2 or self.reserved < 2 or self.fatsz == 0 or
                struct.unpack_from('<H', b, 17)[0] or struct.unpack_from('<H', b, 22)[0] or
                struct.unpack_from('<H', b, 40)[0] & 0x80 or
                self.total * self.bps + offset > size):
            raise ValueError('fat32_bpb')
        if backup not in (0, 0xffff):
            if backup >= self.reserved or leer(f, offset + backup * self.bps, 512) != b:
                raise ValueError('fat32_boot_backup')
        fsinfo = struct.unpack_from('<H', b, 48)[0]
        if fsinfo not in (0, 0xffff):
            if fsinfo >= self.reserved:
                raise ValueError('fat32_fsinfo_bounds')
            info = leer(f, offset + fsinfo * self.bps, 512)
            if info[:4] != b'RRaA' or info[484:488] != b'rrAa' or info[508:] != b'\0\0\x55\xaa':
                raise ValueError('fat32_fsinfo')
            if backup not in (0, 0xffff) and fsinfo + backup < self.reserved:
                if leer(f, offset + (fsinfo + backup) * self.bps, 512) != info:
                    raise ValueError('fat32_fsinfo_backup')
        self.data_sector = self.reserved + self.nfats * self.fatsz
        self.clusters = (self.total - self.data_sector) // self.spc
        self.cluster_bytes = self.bps * self.spc
        if self.clusters < 1 or self.clusters + 2 > self.fatsz * self.bps // 4:
            raise ValueError('fat32_geometry')
        # Bounded comparison; retain only the needed allocation entries.
        first = offset + self.reserved * self.bps
        length = self.fatsz * self.bps
        for pos in range(0, length, CHUNK):
            n = min(CHUNK, length - pos)
            if leer(f, first + pos, n) != leer(f, first + length + pos, n):
                raise ValueError('fat32_divergent')
        self.fat_offset = first
        self.used = set()
        self.files = []

    def chain(self, start):
        cluster = start
        seen = set()
        while cluster < 0x0ffffff8:
            if not 2 <= cluster < self.clusters + 2 or cluster in seen or cluster in self.used:
                raise ValueError('fat32_chain_or_crosslink')
            seen.add(cluster)
            self.used.add(cluster)
            yield cluster
            cluster = struct.unpack('<I', leer(self.f, self.fat_offset + 4 * cluster, 4))[0] & 0x0fffffff
            if len(seen) > self.clusters:
                raise ValueError('fat32_chain_limit')

    def cluster(self, c):
        return leer(self.f, self.offset + (self.data_sector + (c - 2) * self.spc) * self.bps,
                    self.cluster_bytes)

    def file_hash(self, start, length):
        h = hashlib.sha256()
        remaining = length
        if length == 0 and start == 0:
            return h.hexdigest()
        for c in self.chain(start):
            b = self.cluster(c)
            if remaining <= 0:
                raise ValueError('fat32_excess_chain')
            h.update(b[:remaining])
            remaining -= min(remaining, len(b))
        if remaining:
            raise ValueError('fat32_short_chain')
        return h.hexdigest()

    def directory(self, start, prefix='', depth=0, parent=0):
        if depth > 64:
            raise ValueError('fat32_directory_depth')
        ended = False
        names = set()
        pending = []
        for c in self.chain(start):
            b = self.cluster(c)
            for i in range(0, len(b), 32):
                e = b[i:i + 32]
                if ended or e[0] == 0:
                    if pending:
                        raise ValueError('fat32_orphan_lfn')
                    ended = True
                    continue
                if e[0] == 0xe5:
                    pending = []
                    continue
                if e[11] == 15:
                    pending.append(e)
                    if len(pending) > 20:
                        raise ValueError('fat32_lfn_limit')
                    continue
                if e[11] & 8:
                    if pending:
                        raise ValueError('fat32_orphan_lfn')
                    continue
                name = e[:8].decode('ascii').rstrip()
                ext = e[8:11].decode('ascii').rstrip()
                if e[12] & 8:
                    name = name.lower()
                if e[12] & 16:
                    ext = ext.lower()
                name += ('.' + ext) if ext else ''
                if pending:
                    count = len(pending)
                    checksum = 0
                    for byte in e[:11]:
                        checksum = (((checksum & 1) << 7) + (checksum >> 1) + byte) & 255
                    parts = []
                    for n, record in enumerate(pending):
                        expected = count - n + (0x40 if n == 0 else 0)
                        if (record[0] != expected or record[13] != checksum or
                                record[12] != 0 or record[26:28] != b'\0\0'):
                            raise ValueError('fat32_lfn_sequence')
                        parts.insert(0, record[1:11] + record[14:26] + record[28:32])
                    raw = b''.join(parts)
                    units = list(struct.unpack('<%dH' % (len(raw) // 2), raw))
                    if 0 in units:
                        end = units.index(0)
                        if any(u != 0xffff for u in units[end + 1:]):
                            raise ValueError('fat32_lfn_padding')
                        units = units[:end]
                    name = struct.pack('<%dH' % len(units), *units).decode('utf-16le')
                    pending = []
                cluster = (struct.unpack_from('<H', e, 20)[0] << 16) | struct.unpack_from('<H', e, 26)[0]
                if name in ('.', '..'):
                    expected = start if name == '.' else parent
                    if not prefix or not e[11] & 16 or cluster != expected:
                        raise ValueError('fat32_directory_link')
                    continue
                if (not name or name.endswith(('.', ' ')) or
                        any(ord(ch) < 32 or ch in '/\\:*?"<>|[]' for ch in name) or
                        name.casefold() in names):
                    raise ValueError('fat32_unsafe_name')
                names.add(name.casefold())
                path = prefix + name
                length = struct.unpack_from('<I', e, 28)[0]
                if e[11] & 16:
                    self.directory(cluster, path + '/', depth + 1, start if prefix else 0)
                else:
                    if len(self.files) >= 10000:
                        raise ValueError('fat32_file_limit')
                    digest = self.file_hash(cluster, length)
                    self.files.append({'path': path, 'bytes': length, 'sha256': digest})
        if pending:
            raise ValueError('fat32_orphan_lfn')
        return self.files


def fat32(args, size):
    if args.offset < 0 or args.offset % args.sector or args.offset + 512 > size:
        fallo('fat_offset')
    out = None
    if args.salida:
        out = proteger_salida(args.salida, args.ruta)
    if args.dry_run:
        return plan(args, args.ruta, size, 'BPB; FAT1 == FAT2; chains; directories; SHA-256; mtools: mcopy -i SOURCE@@OFFSET ::FILE OUTPUT')
    with abrir(args) as f:
        try:
            fs = FAT32(f, size, args.offset)
            files = fs.directory(fs.root)
        except (ValueError, UnicodeError) as e:
            if str(e).endswith(('_limit', '_depth')):
                salida(args, {'schema': 1, 'mode': 'fat32', 'verified': False, 'reason': str(e)})
                return 3
            salida(args, {'schema': 1, 'mode': 'fat32', 'verified': False, 'reason': str(e)})
            return 1
    if out:
        mcopy = disponible('mcopy')
        if not mcopy:
            print(t('fat.missing', 'Falta mcopy; instala mtools'), file=sys.stderr)
            return 2
        os.mkdir(out, 0o700)
        for item in files:
            target = os.path.join(out, item['path'])
            os.makedirs(os.path.dirname(target), mode=0o700, exist_ok=True)
            with abrir(args):
                r = ejecutar([mcopy, '-n', '-i', args.ruta + '@@' + str(args.offset),
                              '::/' + item['path'], target], size)
            if r.returncode != 0:
                return 3
            sin_enlaces(target)
            if not os.path.isfile(target) or os.stat(target).st_size != item['bytes']:
                return 1
            with open(target, 'rb') as f:
                if sha(f, item['bytes']) != item['sha256']:
                    return 1
    salida(args, {'schema': 1, 'mode': 'fat32', 'verified': True, 'files': files,
                  'hidden_sectors': fs.hidden, 'output': out})
    return 0


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument('modo', choices=('clonar', 'fat32'))
    parser_destino(p)
    p.add_argument('--salida')
    p.add_argument('--mapa')
    p.add_argument('--offset', type=int, default=0)
    args = p.parse_args(argv)
    def run():
        if args.salida is not None and not args.salida:
            fallo('empty_output')
        if args.modo == 'clonar' and (not args.salida or not args.mapa):
            fallo('clone_requires_output_and_map')
        if args.modo == 'clonar' and args.offset != 0:
            fallo('clone_offset_unsupported')
        if args.modo == 'fat32' and args.mapa is not None:
            fallo('fat_map_unsupported')
        path, size = destino(args)
        return clonar(args, size) if args.modo == 'clonar' else fat32(args, size)
    return main_seguro(run)


if __name__ == '__main__':
    sys.exit(main())
