"""Injected sequential capacity experiment; deliberately no CLI or path opener.

The caller owns authorization, identity, exclusive access and teardown. Adapter:
read(offset, length) -> bytes; write(offset, bytes) -> count; fsync();
cold_reopen() -> True only after cache invalidation and reopening the same target.
False/None is not evidence of cold reads. This is not a production fallback yet.
"""
import hashlib
import math
import os
import struct

_MAGIC = b'FORJAP01'
_HEADER = struct.Struct('>8s16sQ')
_MAX_BLOCK = 1024 * 1024


def patron(seed, lba, sector=512):
    """Reproducible, position-bearing, nonuniform sector with authenticated body."""
    header = _HEADER.pack(_MAGIC, seed, lba)
    return header + hashlib.shake_256(header).digest(sector - _HEADER.size)


def recuperar(data, seed, sector=512):
    if len(data) != sector:
        return None
    magic, nonce, lba = _HEADER.unpack(data[:_HEADER.size])
    if magic != _MAGIC or nonce != seed or data != patron(seed, lba, sector):
        return None
    return lba


def medir(adapter, advertised_bytes, sector=512, block_bytes=_MAX_BLOCK, seed=None):
    """Destructive experiment on an already-owned injected target, constant RAM.

    Successful negative evidence is deliberately narrow: a stable discarded tail
    or a consistent modulo alias, followed by a fresh-seed full prefix pass and
    a destructive boundary challenge. Other corruption/errors remain ambiguous.
    No result promises physical durability or authorizes production writes.
    """
    result = dict(schema=1, mode='medir', verdict='inconclusive',
                  advertised_bytes=advertised_bytes, verified_prefix_bytes=0,
                  mechanism=None, rc=3)
    if (type(advertised_bytes) is not int or type(sector) is not int or
            type(block_bytes) is not int or sector < 512 or
            sector > _MAX_BLOCK or advertised_bytes <= 0 or
            advertised_bytes % sector or block_bytes < sector or
            block_bytes > _MAX_BLOCK):
        result['rc'] = 2
        return result
    seed = os.urandom(16) if seed is None else seed
    if not isinstance(seed, bytes) or len(seed) != 16:
        result['rc'] = 2
        return result
    count = advertised_bytes // sector
    batch = block_bytes // sector

    def cold():
        adapter.fsync()
        if adapter.cold_reopen() is not True:
            raise OSError('cold_read_unverified')

    def write_range(n, nonce):
        for start in range(0, n, batch):
            end = min(start + batch, n)
            data = b''.join(patron(nonce, lba, sector) for lba in range(start, end))
            if adapter.write(start * sector, data) != len(data):
                raise OSError('short_write')

    def scan(n, nonce):
        for start in range(0, n, batch):
            end = min(start + batch, n)
            data = adapter.read(start * sector, (end - start) * sector)
            if len(data) != (end - start) * sector:
                raise OSError('short_read')
            for i, lba in enumerate(range(start, end)):
                yield lba, recuperar(data[i * sector:(i + 1) * sector], nonce, sector)

    try:
        write_range(count, seed)
        cold()
        prefix = 0
        tail = False
        discard = True
        delta = 0
        shifted = False
        for lba, recovered in scan(count, seed):
            if recovered == lba:
                if not tail:
                    prefix += 1
                else:
                    discard = False
            else:
                tail = True
                if recovered is not None:
                    discard = False
            if recovered is not None:
                if recovered >= count:
                    raise OSError('out_of_range_pattern')
                delta = math.gcd(delta, abs(recovered - lba))
                shifted = shifted or recovered != lba
        if prefix == count:
            candidate, mechanism = count, None
        elif discard and 0 < prefix < count:
            candidate, mechanism = prefix, 'discard'
        elif shifted and 0 < delta < count:
            candidate, mechanism = delta, 'alias'
            # Infer from all recovered addresses, never from first bad LBA.
            for lba, recovered in scan(count, seed):
                low = lba % candidate
                expected = low + ((count - 1 - low) // candidate) * candidate
                if recovered != expected:
                    raise OSError('inconsistent_alias')
        else:
            raise OSError('unstable_boundary')

        fresh = hashlib.sha256(seed + b'prefix').digest()[:16]
        write_range(candidate, fresh)
        cold()
        if any(recovered != lba for lba, recovered in scan(candidate, fresh)):
            raise OSError('prefix_revalidation')
        if mechanism is not None:
            # Challenge the first excluded sector, then reread both borders and
            # low sentinel. Alias must wrap to zero; discard must change nothing.
            before = adapter.read(candidate * sector, sector)
            challenge = patron(fresh, candidate, sector)
            if adapter.write(candidate * sector, challenge) != sector:
                raise OSError('short_write')
            cold()
            low = adapter.read(0, sector)
            edge = adapter.read((candidate - 1) * sector, sector)
            high = adapter.read(candidate * sector, sector)
            if edge != patron(fresh, candidate - 1, sector) and candidate > 1:
                raise OSError('boundary_damage')
            if mechanism == 'discard':
                if low != patron(fresh, 0, sector) or high != before or high == challenge:
                    raise OSError('discard_disagrees')
            elif low != challenge or high != challenge:
                raise OSError('alias_disagrees')
            # Restore and verify every sector after the alias challenge.
            write_range(candidate, fresh)
            cold()
            if any(recovered != lba for lba, recovered in scan(candidate, fresh)):
                raise OSError('final_revalidation')
        result.update(verdict='healthy' if mechanism is None else 'counterfeit',
                      verified_prefix_bytes=candidate * sector,
                      mechanism=mechanism, rc=0 if mechanism is None else 1)
    except (OSError, EOFError) as exc:
        result['error'] = type(exc).__name__
    return result
