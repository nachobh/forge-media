#!/usr/bin/env python3
"""Read-only inspection engines. No implicit host discovery."""
import argparse
import errno
import hashlib
import json
import re
import shlex
import struct
import time
import zlib
from i18n import t
from extras_comun import (CHUNK, abrir, destino, disponible, ejecutar, fallo,
                          main_seguro, parser_destino, plan, salida)


def leer(f, offset, length):
    f.seek(offset)
    data = f.read(length)
    if len(data) != length:
        raise ValueError('short_read:%d:%d' % (offset, length))
    return data


def sha(f, length):
    h = hashlib.sha256()
    done = 0
    while done < length:
        b = f.read(min(CHUNK, length - done))
        if not b:
            raise ValueError('short_read:%d' % done)
        done += len(b)
        h.update(b)
    return h.hexdigest()


def parse_lsblk(text, legacy=False):
    """Normalize util-linux JSON trees and old -P key/value rows."""
    if not legacy:
        obj = json.loads(text)
        def normalize(rows):
            if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
                raise ValueError('lsblk_shape')
            result = []
            for row in rows:
                item = dict((k.lower(), v) for k, v in row.items())
                if 'size' in item and item['size'] is not None:
                    item['size'] = int(item['size'])
                item['children'] = normalize(item.get('children') or [])
                result.append(item)
            return result
        if not isinstance(obj, dict) or 'blockdevices' not in obj:
            raise ValueError('lsblk_shape')
        return normalize(obj['blockdevices'])
    rows = []
    for line in text.splitlines():
        row = dict(field.split('=', 1) for field in shlex.split(line))
        row = dict((k.lower(), v) for k, v in row.items())
        if 'size' in row:
            row['size'] = int(row['size'])
        row['children'] = []
        rows.append(row)
    return rows


def gpt(f, lba, size, sector):
    result = {'lba': lba, 'present': False, 'valid': False, 'partitions': []}
    h = leer(f, lba * sector, sector)
    if h[:8] != b'EFI PART':
        return result
    result['present'] = True
    length, crc = struct.unpack_from('<II', h, 12)
    if not 92 <= length <= sector:
        return result
    raw = bytearray(h[:length])
    raw[16:20] = b'\0' * 4
    current, backup, first, last = struct.unpack_from('<QQQQ', h, 24)
    entry_lba, count, entry_size, entries_crc = struct.unpack_from('<QIII', h, 72)
    result.update({'backup_lba': backup, 'first_usable': first, 'last_usable': last,
                   'disk_guid': h[56:72].hex(), 'entries_crc': entries_crc})
    if (current != lba or backup >= size // sector or first > last or
            last >= size // sector or entry_size < 128 or entry_size % 8 or
            count > 16384 or count * entry_size > 16 * CHUNK or
            entry_lba * sector + count * entry_size > size):
        return result
    entries = leer(f, entry_lba * sector, count * entry_size)
    result['valid'] = ((zlib.crc32(raw) & 0xffffffff) == crc and
                       (zlib.crc32(entries) & 0xffffffff) == entries_crc)
    for n in range(count):
        entry = entries[n * entry_size:(n + 1) * entry_size]
        if entry[:16] == b'\0' * 16:
            continue
        start, end = struct.unpack_from('<QQ', entry, 32)
        if start < first or end > last or end < start:
            result['valid'] = False
        result['partitions'].append({'index': n + 1, 'start': start,
                                      'sectors': end - start + 1,
                                      'type': entry[:16].hex()})
    return result


def tablas(f, size, sector):
    mbr = leer(f, 0, 512)
    partitions = []
    errors = []
    extended = []
    if mbr[510:512] == b'\x55\xaa':
        for n in range(4):
            entry = mbr[446 + 16 * n:462 + 16 * n]
            kind = entry[4]
            start, length = struct.unpack_from('<II', entry, 8)
            if kind:
                partitions.append({'index': n + 1, 'type': '%02x' % kind,
                                   'start': start, 'sectors': length})
                if kind in (5, 15, 133):
                    extended.append((start, length))
    for base, extent in extended:
        cursor = base
        seen = set()
        for _ in range(128):
            if cursor in seen or not base <= cursor < base + extent or (cursor + 1) * sector > size:
                errors.append('ebr_cycle_or_bounds')
                break
            seen.add(cursor)
            ebr = leer(f, cursor * sector, 512)
            if ebr[510:] != b'\x55\xaa':
                errors.append('ebr_signature')
                break
            e = ebr[446:462]
            start, length = struct.unpack_from('<II', e, 8)
            if e[4]:
                partitions.append({'index': len(partitions) + 1, 'type': '%02x' % e[4],
                                   'start': cursor + start, 'sectors': length, 'ebr': cursor})
            link = ebr[462:478]
            if not link[4]:
                break
            cursor = base + struct.unpack_from('<I', link, 8)[0]
        else:
            errors.append('ebr_limit')
    protective = any(p['type'] == 'ee' for p in partitions)
    table = 'dos' if partitions else 'none'
    primary = secondary = None
    if protective or leer(f, sector, 8) == b'EFI PART':
        primary = gpt(f, 1, size, sector)
        secondary = gpt(f, size // sector - 1, size, sector)
        table = 'hybrid' if any(p['type'] != 'ee' for p in partitions) else 'gpt'
        if not primary['valid'] or not secondary['valid']:
            errors.append('gpt_crc_or_geometry')
        elif (primary['backup_lba'] != secondary['lba'] or secondary['backup_lba'] != 1 or
              any(primary[k] != secondary[k] for k in ('disk_guid', 'entries_crc', 'partitions', 'first_usable', 'last_usable'))):
            errors.append('gpt_disagreement')
        if table == 'hybrid':
            for p in partitions:
                if p['type'] != 'ee' and not any(p['start'] == g['start'] and p['sectors'] == g['sectors']
                                               for g in primary['partitions']):
                    errors.append('hybrid_divergence')
    for p in partitions:
        if not p['sectors'] or (p['start'] + p['sectors']) * sector > size:
            errors.append('partition_bounds')
    return {'table': table, 'partitions': partitions, 'gpt_primary': primary,
            'gpt_secondary': secondary, 'errors': errors}


def analizar(args, size):
    with abrir(args) as f:
        data = tablas(f, size, args.sector)
    data.update({'schema': 1, 'mode': 'analizar', 'size_bytes': size,
                 'logical_sector': args.sector, 'sectors': size // args.sector,
                 'provenance': ['stdlib'], 'signatures': [], 'external': {}, 'discrepancies': []})
    for name, options in (('sfdisk', ['--json']), ('blkid', ['-p', '-o', 'export']),
                          ('fdisk', ['-l'])):
        binary = disponible(name)
        if not binary:
            data['external'][name] = {'available': False}
            continue
        with abrir(args):
            r = ejecutar([binary] + options + [args.ruta], size)
        item = {'available': True, 'rc': r.returncode, 'output': r.stdout}
        data['external'][name] = item
        data['provenance'].append(name)
        if name == 'blkid' and r.returncode == 0:
            data['signatures'] = [dict(line.split('=', 1) for line in r.stdout.splitlines() if '=' in line)]
        if name == 'sfdisk' and r.returncode == 0:
            try:
                item['parsed'] = json.loads(r.stdout)
                label = item['parsed']['partitiontable']['label']
                if label != data['table'] and data['table'] != 'hybrid':
                    data['discrepancies'].append('sfdisk_label')
            except (ValueError, KeyError):
                data['discrepancies'].append('sfdisk_json')
    if args.dispositivo:
        binary = disponible('lsblk')
        if binary:
            cols = 'NAME,PATH,SIZE,TYPE,LOG-SEC,MODEL,SERIAL'
            r = ejecutar([binary, '-J', '-b', '-o', cols, args.ruta], size)
            legacy = r.returncode != 0
            if legacy:
                r = ejecutar([binary, '-P', '-b', '-o', cols, args.ruta], size)
            if r.returncode == 0:
                data['external']['lsblk'] = parse_lsblk(r.stdout, legacy)
            else:
                data['discrepancies'].append('lsblk_failed')
    salida(args, data)
    return 1 if data['errors'] else (3 if data['discrepancies'] else 0)


def barrer(f, size, chunk=CHUNK):
    errors = []
    offset = 0
    max_latency = 0.0
    while offset < size:
        n = min(chunk, size - offset)
        start = time.monotonic()
        try:
            f.seek(offset)
            data = f.read(n)
            if len(data) != n:
                errors.append({'offset': offset, 'length': n, 'read': len(data), 'kind': 'short'})
                break
        except OSError as e:
            errors.append({'offset': offset, 'length': n, 'kind': 'eio' if e.errno == errno.EIO else 'io', 'errno': e.errno})
            break  # Do not keep stressing a failing original.
        max_latency = max(max_latency, time.monotonic() - start)
        offset += n
    verdict = 'healthy' if not errors else ('negative' if errors[0]['kind'] == 'eio' else 'inconclusive')
    return {'schema': 1, 'mode': 'superficie', 'verdict': verdict, 'read_bytes': offset,
            'size_bytes': size, 'errors': errors, 'max_latency_seconds': max_latency,
            'proves_capacity': False}, (0 if not errors else (1 if verdict == 'negative' else 3))


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument('modo', choices=('analizar', 'superficie', 'checksum'))
    parser_destino(p)
    p.add_argument('--bytes', type=int)
    p.add_argument('--esperar')
    args = p.parse_args(argv)
    def run():
        path, size = destino(args)
        if args.bytes is not None and (args.modo != 'checksum' or not 0 < args.bytes <= size):
            fallo('invalid_bytes')
        if args.esperar is not None and (args.modo != 'checksum' or not re.fullmatch(r'[0-9a-fA-F]{64}', args.esperar)):
            fallo('invalid_sha256')
        if size < 512 and args.modo == 'analizar':
            fallo('image_too_small')
        if args.dry_run:
            actions = {'analizar': 'stdlib MBR/EBR/GPT CRC; sfdisk --json; blkid -p -o export; fdisk -l',
                       'superficie': t('m1.surface.plan', 'lectura por tramos de hasta 1 MiB; detenerse al primer error; no demuestra capacidad real'),
                       'checksum': 'SHA-256 bytes=%s expected=%s' % (args.bytes or size, args.esperar or '-')}
            return plan(args, path, size, actions[args.modo])
        if args.modo == 'analizar':
            return analizar(args, size)
        with abrir(args) as f:
            if args.modo == 'superficie':
                data, rc = barrer(f, size)
            else:
                digest = sha(f, args.bytes or size)
                match = None if not args.esperar else digest == args.esperar.lower()
                data = {'schema': 1, 'mode': 'checksum', 'bytes': args.bytes or size,
                        'sha256': digest, 'matches': match}
                rc = 1 if match is False else 0
        salida(args, data)
        return rc
    return main_seguro(run)


if __name__ == '__main__':
    import sys
    sys.exit(main())
