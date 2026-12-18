"""Pure, read-only M3 table validation and deterministic sfdisk export.

``disenar_tabla(f, size, sector)`` accepts an already-authorized seekable binary
stream; it never opens paths, discovers devices or runs commands. LBAs and sizes
are logical sectors, end is exclusive. Invalid/unknown/hybrid tables have no
executable script. Hybrid inspection is supported, creation is deliberately not.
"""
import struct
import uuid
import zlib

EXTENDED = (0x05, 0x0f, 0x85)
MAX_ENTRIES_BYTES = 16 * 1024 * 1024


def disenar_tabla(f, size, sector):
    """Return schema=1, mode=disenar, table, partitions, errors and script.

    Errors are stable English codes, with concrete locations in ``details``.
    Partition indices preserve empty primary slots and logical indices start at
    five. GUIDs use canonical UUID notation (GPT stores their first fields LE).
    Short reads and malformed metadata are negative results, not repair plans.
    The caller owns authorization, f lifetime, and any subsequent execution.
    """
    out = {'schema': 1, 'mode': 'disenar', 'table': 'none',
           'size_bytes': size, 'logical_sector': sector, 'partitions': [],
           'errors': [], 'details': [], 'script': ''}

    def error(code, **detail):
        if code not in out['errors']:
            out['errors'].append(code)
        out['details'].append(dict({'code': code}, **detail))

    if (type(size) is not int or type(sector) is not int or
            sector not in (512, 4096) or size < sector * 3 or size % sector):
        error('invalid_geometry')
        return out
    total = size // sector

    def read(lba, length):
        if lba < 0 or lba * sector + length > size:
            raise ValueError('read_bounds')
        f.seek(lba * sector)
        b = f.read(length)
        if len(b) != length:
            raise ValueError('short_read')
        return b

    def entry(b, index, base=0):
        kind = b[4]
        start, length = struct.unpack_from('<II', b, 8)
        if not kind:
            if start or length or b[0]:
                error('unused_entry_data', index=index)
            return None
        p = {'index': index, 'type': '%02x' % kind, 'start': base + start,
             'sectors': length, 'bootable': b[0] == 0x80}
        if b[0] not in (0, 0x80):
            error('invalid_boot_flag', index=index)
        if (not length or not p['start'] or p['start'] + length > total or
                (kind != 0xee and p['start'] + length > 0x100000000)):
            error('partition_bounds', index=index, start=p['start'], sectors=length)
        return p

    def overlaps(parts):
        for n, a in enumerate(parts):
            for b in parts[n + 1:]:
                lo = max(a['start'], b['start'])
                hi = min(a['start'] + a['sectors'], b['start'] + b['sectors'])
                if lo < hi:
                    error('partition_overlap', indices=[a['index'], b['index']],
                          start=lo, end=hi)

    def parse_gpt(lba):
        h = read(lba, sector)
        if h[:8] != b'EFI PART':
            error('gpt_signature', lba=lba)
            return None
        revision, length, crc, reserved = struct.unpack_from('<IIII', h, 8)
        if length < 92 or length > sector or revision != 0x10000 or reserved:
            error('gpt_header_geometry', lba=lba)
            return None
        raw = bytearray(h[:length])
        raw[16:20] = b'\0' * 4
        if zlib.crc32(raw) & 0xffffffff != crc:
            error('gpt_header_crc', lba=lba)
        current, backup, first, last = struct.unpack_from('<QQQQ', h, 24)
        location, count, width, checksum = struct.unpack_from('<QIII', h, 72)
        if (not count or count > 16384 or width < 128 or width % 128 or
                width & (width - 1) or count * width > MAX_ENTRIES_BYTES):
            error('gpt_entries_geometry', lba=lba)
            return None
        if count * width < 16384:
            error('gpt_entries_geometry', lba=lba)
        if width != 128:
            # sfdisk cannot select a nonstandard entry width; never silently
            # publish a script that would change the reserved geometry.
            error('gpt_entry_size_unsupported', lba=lba, entry_size=width)
        span = (count * width + sector - 1) // sector
        # Arrays must lie outside the usable interval, on their proper side.
        valid = (current == lba and backup == (total - 1 if lba == 1 else 1)
                 and 2 + span <= first <= last < total - span - 1
                 and ((lba == 1 and 2 <= location and location + span <= first)
                      or (lba == total - 1 and last < location and location + span <= lba)))
        if not valid:
            error('gpt_reservations', lba=lba)
        if location < 2 or location + span > total - 1:
            error('gpt_entries_geometry', lba=lba)
            return None
        array = read(location, count * width)
        if zlib.crc32(array) & 0xffffffff != checksum:
            error('gpt_entries_crc', lba=lba)
        parts = []
        guids = set()
        for n in range(count):
            e = array[n * width:(n + 1) * width]
            if e[:16] == b'\0' * 16:
                continue
            start, end, attrs = struct.unpack_from('<QQQ', e, 32)
            guid = str(uuid.UUID(bytes_le=e[16:32]))
            if guid in guids or guid == str(uuid.UUID(int=0)):
                error('gpt_partition_guid', lba=lba, index=n + 1)
            guids.add(guid)
            try:
                name = e[56:128].decode('utf-16-le').split('\0', 1)[0]
            except UnicodeDecodeError:
                name = ''
                error('gpt_partition_name', lba=lba, index=n + 1)
            p = {'index': n + 1, 'type': str(uuid.UUID(bytes_le=e[:16])),
                 'uuid': guid, 'start': start, 'sectors': end - start + 1,
                 'name': name, 'attrs': attrs}
            if start < first or end > last or end < start:
                error('partition_bounds', lba=lba, index=n + 1, start=start, end=end + 1)
            parts.append(p)
        disk_guid = str(uuid.UUID(bytes_le=h[56:72]))
        if disk_guid == str(uuid.UUID(int=0)):
            error('gpt_disk_guid', lba=lba)
        return {'disk_guid': disk_guid, 'first_usable': first, 'last_usable': last,
                'entry_count': count, 'entry_size': width,
                'partitions': parts, 'array': array}

    try:
        mbr = read(0, 512)
        if mbr[510:] != b'\x55\xaa':
            error('mbr_signature')
            return out
        primary = []
        for n in range(4):
            p = entry(mbr[446 + n * 16:462 + n * 16], n + 1)
            if p:
                primary.append(p)
        out['partitions'] = primary[:]
        protective = [p for p in primary if p['type'] == 'ee']
        if protective or read(1, 8) == b'EFI PART':
            mirrors = [p for p in primary if p['type'] != 'ee']
            out['table'] = 'hybrid' if mirrors else 'gpt'
            if len(protective) != 1 or protective[0]['start'] != 1 or protective[0]['bootable']:
                error('protective_mbr')
            elif (not mirrors and protective[0]['sectors'] != min(total - 1, 0xffffffff)):
                error('protective_mbr')
            a, b = parse_gpt(1), parse_gpt(total - 1)
            for key, header, lba in (('gpt_primary', a, 1), ('gpt_secondary', b, total - 1)):
                out[key] = dict((k, v) for k, v in (header or {}).items() if k not in ('array', 'partitions'))
                out[key]['lba'] = lba
                out[key]['valid'] = header is not None and not any(d.get('lba') == lba for d in out['details'])
            if a:
                out['partitions'] = a['partitions']
                out['gpt'] = dict((k, v) for k, v in a.items() if k not in ('array', 'partitions'))
                overlaps(a['partitions'])
            if a and b and a != b:
                error('gpt_disagreement')
            if mirrors:
                out['mirrors'] = mirrors
                overlaps(primary)
                matched = set()
                compatible = {
                    'c12a7328-f81f-11d2-ba4b-00a0c93ec93b': ('ef',),
                    'ebd0a0a2-b9e5-4433-87c0-68b6b72699c7': ('07', '0b', '0c', '06', '0e', '01'),
                    '0fc63daf-8483-4772-8e79-3d69d8477de4': ('83',),
                    '0657fd6d-a4ab-43c4-84e5-0933c84b4f4f': ('82',),
                    '48465300-0000-11aa-aa11-00306543ecac': ('af',),
                }
                for p in mirrors:
                    candidates = [g for g in (a['partitions'] if a else [])
                                  if g['start'] == p['start'] and g['sectors'] == p['sectors']]
                    if len(candidates) != 1 or candidates[0]['index'] in matched or int(p['type'], 16) in EXTENDED:
                        error('hybrid_divergence', index=p['index'], start=p['start'], sectors=p['sectors'])
                    else:
                        matched.add(candidates[0]['index'])
                        allowed = compatible.get(candidates[0]['type'])
                        if allowed is not None and p['type'] not in allowed:
                            error('hybrid_type_divergence', index=p['index'],
                                  gpt_index=candidates[0]['index'])
                overlaps(mirrors)
                out['experimental'] = True
        else:
            out['table'] = 'dos' if primary else 'none'
            extended = [p for p in primary if int(p['type'], 16) in EXTENDED]
            if len(extended) > 1:
                error('multiple_extended')
            overlaps(primary)
            logical = []
            ebrs = []
            for ext in extended:
                base, limit = ext['start'], ext['start'] + ext['sectors']
                cursor, seen = base, set()
                for unused in range(128):
                    if cursor in seen:
                        error('ebr_cycle', lba=cursor)
                        break
                    if not base <= cursor < min(limit, total):
                        error('ebr_bounds', lba=cursor)
                        break
                    seen.add(cursor)
                    ebrs.append(cursor)
                    e = read(cursor, 512)
                    if e[510:] != b'\x55\xaa':
                        error('ebr_signature', lba=cursor)
                        break
                    if any(e[478:510]):
                        error('ebr_extra_entries', lba=cursor)
                    p = entry(e[446:462], 5 + len(logical), cursor)
                    if p:
                        p['ebr'] = cursor
                        if int(p['type'], 16) in EXTENDED + (0xee,):
                            error('logical_type', index=p['index'])
                        if p['start'] <= cursor or p['start'] < base or p['start'] + p['sectors'] > limit:
                            error('logical_containment', index=p['index'], extended_index=ext['index'])
                        logical.append(p)
                    else:
                        error('ebr_empty', lba=cursor)
                    link = e[462:478]
                    rel, length = struct.unpack_from('<II', link, 8)
                    if not link[4]:
                        if rel or length:
                            error('ebr_link', lba=cursor)
                        break
                    if link[4] not in EXTENDED or link[0] or not length or not rel or base + rel + length > limit:
                        error('ebr_link', lba=cursor)
                        break
                    cursor = base + rel
                else:
                    error('ebr_limit')
            overlaps(logical)
            for p in logical:
                for lba in ebrs:
                    if p['start'] <= lba < p['start'] + p['sectors']:
                        error('ebr_overlap', index=p['index'], lba=lba)
            out['partitions'].extend(logical)
            out['disk_id'] = '%08x' % struct.unpack_from('<I', mbr, 440)[0]
        for p in out['partitions']:
            p['start_bytes'] = p['start'] * sector
            p['size_bytes'] = p['sectors'] * sector
            p['aligned_mib'] = p['start_bytes'] % (1024 * 1024) == 0
        if out['table'] == 'none':
            error('no_partition_table')
        if not out['errors'] and out['table'] in ('dos', 'gpt'):
            out['script'] = _script(out)
    except (ValueError, OSError) as exc:
        error('table_read_error', reason=str(exc))
    return out


def _script(data):
    label = data['table']
    lines = ['label: ' + label,
             'label-id: ' + ('0x' + data['disk_id'] if label == 'dos' else data['gpt']['disk_guid']),
             'unit: sectors', 'sector-size: %d' % data['logical_sector']]
    if label == 'gpt':
        g = data['gpt']
        lines.extend(['first-lba: %d' % g['first_usable'],
                      'last-lba: %d' % g['last_usable'],
                      'table-length: %d' % g['entry_count']])
    lines.append('')
    for p in data['partitions']:
        line = '%d : start=%d, size=%d, type=%s' % (p['index'], p['start'], p['sectors'], p['type'])
        if label == 'dos' and p['bootable']:
            line += ', bootable'
        if label == 'gpt':
            # sfdisk quoted strings use hexadecimal escaping for unsafe bytes.
            name = ''.join(chr(b) if 32 <= b < 127 and chr(b) not in '\\"' else '\\x%02x' % b
                           for b in p['name'].encode('utf-8'))
            line += ', uuid=%s, name="%s"' % (p['uuid'], name)
            if p['attrs']:
                names = {0: 'RequiredPartition', 1: 'NoBlockIOProtocol', 2: 'LegacyBIOSBootable'}
                line += ', attrs="%s"' % ','.join(names.get(n, 'GUID:%d' % n)
                                                  for n in range(64) if p['attrs'] & (1 << n))
        lines.append(line)
    return '\n'.join(lines) + '\n'
