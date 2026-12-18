"""Bounded ISO9660/Rock Ridge and ZIP manifests. No host paths are opened here."""
import collections
import re
import stat
import struct
import unicodedata
import zipfile
import zlib

SECTOR = 2048
FAT_MAX = (1 << 32) - 1
MAX_TOTAL = 16 << 30
MAX_ENTRIES = 50000
MAX_DEPTH = 32
MAX_META = 64 << 20
MAX_ZIP_DIRECTORY = 16 << 20
CHUNK = 1 << 20


class Unsafe(ValueError):
    pass


class Unrecognized(ValueError):
    pass


def require(condition):
    if not condition:
        raise Unsafe()


def component(name):
    require(name and name not in ('.', '..') and not name.endswith((' ', '.')) and
            len(name.encode('utf-8')) <= 255 and not any(
                ord(c) < 32 or ord(c) == 127 or c in '/\\:<>"|?*' for c in name))
    stem = name.split('.')[0].rstrip(' ').upper()
    require(stem not in ('CON', 'PRN', 'AUX', 'NUL') and
            not re.fullmatch(r'(?:COM|LPT)[1-9¹²³]', stem))
    return name


Member = collections.namedtuple('Member', 'path directory size ref')


class Manifest:
    def __init__(self):
        self.members = {}
        self._keys = {}
        self._explicit = set()
        self.total = 0

    def add(self, path, directory, size=0, ref=None):
        require(path and len(path) <= MAX_DEPTH and 0 <= size <= FAT_MAX and
                sum(len(part.encode('utf-8')) + 1 for part in path) <= 3072)
        for part in path:
            component(part)
        for depth in range(1, len(path) + 1):
            parent = path[:depth]
            key = tuple(unicodedata.normalize('NFC', part.casefold()) for part in parent)
            previous = self._keys.get(key)
            final = depth == len(path)
            is_dir = directory or not final
            if previous is not None:
                require(previous == parent and self.members[parent].directory == is_dir)
            else:
                require(len(self.members) < MAX_ENTRIES)
                self._keys[key] = parent
                self.members[parent] = Member(parent, is_dir, size if final else 0,
                                              ref if final else None)
            if final:
                require(parent not in self._explicit)
                self._explicit.add(parent)
        self.total += size
        require(self.total <= MAX_TOTAL)


def both(data, start, width):
    require(start + width * 2 <= len(data))
    number = int.from_bytes(data[start:start + width], 'little')
    require(number == int.from_bytes(data[start + width:start + width * 2], 'big'))
    return number


class Iso:
    kind = 'iso9660'

    def __init__(self, stream, size):
        self.stream = stream
        self.size = size
        self.meta = 0
        self.manifest = Manifest()
        self.dirs = set()
        self.rr = False
        self.alternate_tree = False
        self._initialize()

    def read_at(self, offset, length):
        require(0 <= offset <= self.size and 0 <= length <= self.size - offset)
        self.stream.seek(offset)
        data = self.stream.read(length)
        require(len(data) == length)
        return data

    def read_meta(self, offset, length):
        self.meta += length
        require(self.meta <= MAX_META)
        return self.read_at(offset, length)

    def _initialize(self):
        primary = None
        ended = False
        for sector in range(16, 16 + 64):
            vd = self.read_meta(sector * SECTOR, SECTOR)
            require(vd[1:7] == b'CD001\x01')
            if vd[0] == 255:
                ended = True
                break
            if vd[0] == 1:
                require(primary is None)
                primary = vd
            else:
                require(vd[0] in (0, 2, 3))
                self.alternate_tree |= vd[0] in (2, 3)
        require(ended and primary is not None and both(primary, 128, 2) == SECTOR and
                both(primary, 120, 2) == both(primary, 124, 2) == 1)
        volume = both(primary, 80, 4) * SECTOR
        require((sector + 1) * SECTOR <= volume <= self.size)
        self.size = volume
        require(primary[156] == 34)
        offset, length, directory, name, extra = self.record(primary[156:190])
        require(directory and name == b'\0' and not extra)
        self.walk((), offset, length, (offset, length))

    def record(self, rec):
        require(len(rec) >= 34 and rec[0] == len(rec) and rec[1] == rec[26] == rec[27] == 0 and
                both(rec, 28, 2) == 1 and not rec[25] & ~3)
        offset = both(rec, 2, 4) * SECTOR
        size = both(rec, 10, 4)
        require(offset <= self.size and size <= self.size - offset)
        count = rec[32]
        start = 33 + count + (not count % 2)
        require(count and start <= len(rec))
        return offset, size, bool(rec[25] & 2), rec[33:33 + count], rec[start:]

    def susp(self, data, directory, dot=False):
        """Only names and regular-file/directory metadata; no relocation or links."""
        name = []
        more = False
        seen_px = False
        chunks = set()
        for _ in range(8):
            cont = None
            pos = 0
            while pos + 4 <= len(data):
                sig, length, version = data[pos:pos + 2], data[pos + 2], data[pos + 3]
                if sig == b'\0\0' and length == version == 0:
                    break
                require(4 <= length <= len(data) - pos and version == 1)
                field = data[pos:pos + length]
                pos += length
                if sig == b'ST':
                    require(length == 4)
                    pos = len(data)
                    break
                if sig == b'CE':
                    require(length == 28 and cont is None)
                    sector, skip, count = [both(field, at, 4) for at in (4, 12, 20)]
                    require(skip < SECTOR and 0 < count <= 65536)
                    cont = (sector * SECTOR + skip, count)
                    require(cont not in chunks)
                    chunks.add(cont)
                elif sig == b'NM':
                    require(length >= 6 and not dot and field[4] in (0, 1) and (not name or more))
                    name.append(field[5:])
                    more = bool(field[4])
                    require(sum(map(len, name)) <= 255)
                elif sig == b'PX':
                    require(not seen_px and length in (36, 44))
                    seen_px = True
                    mode = both(field, 4, 4)
                    links = both(field, 12, 4)
                    require((stat.S_ISDIR(mode) and directory and links >= 1) or
                            (stat.S_ISREG(mode) and not directory and links == 1))
                elif sig == b'SP':
                    require(dot and field == b'SP\x07\x01\xbe\xef\0')
                else:
                    require(sig in (b'ER', b'ES', b'RR', b'TF', b'PD', b'AA', b'AL'))
            require(not any(data[pos:]))
            if cont is None:
                require(not more)
                return b''.join(name) if name else None
            data = self.read_meta(*cont)
        raise Unsafe()

    def walk(self, path, offset, length, parent):
        require(len(path) <= MAX_DEPTH and offset >= 16 * SECTOR and length > 0 and
                offset not in self.dirs and len(self.dirs) < MAX_ENTRIES)
        self.dirs.add(offset)
        data = self.read_meta(offset, length)
        cursor = count = 0
        while cursor < length:
            size = data[cursor]
            if not size:
                end = min(length, (cursor // SECTOR + 1) * SECTOR)
                require(not any(data[cursor:end]))
                cursor = end
                continue
            require(cursor % SECTOR + size <= SECTOR)
            item_offset, item_size, directory, raw, extra = self.record(data[cursor:cursor + size])
            cursor += size
            if count < 2:
                require(raw == (b'\0' if count == 0 else b'\1') and directory and
                        (item_offset, item_size) == ((offset, length) if not count else parent))
                if not path and not count and extra.startswith(b'SP'):
                    require(extra[:7] == b'SP\x07\x01\xbe\xef\0')
                    self.rr = True
                if self.rr:
                    self.susp(extra, True, dot=True)
                else:
                    require(not any(extra))
            else:
                require(self.rr or not any(extra))
                name = self.susp(extra, directory) if self.rr else None
                if name is None:
                    require(raw not in (b'\0', b'\1'))
                    name = re.sub(br';[0-9]+$', b'', raw)
                    if name.endswith(b'.'):
                        name = name[:-1]
                    require(b';' not in name)
                child = path + (component(name.decode('utf-8')),)
                self.manifest.add(child, directory, 0 if directory else item_size, item_offset)
                if directory:
                    self.walk(child, item_offset, item_size, (offset, length))
            count += 1
        require(count >= 2)

    def chunks(self, member):
        for start in range(0, member.size, CHUNK):
            yield self.read_at(member.ref + start, min(CHUNK, member.size - start))


class BoundedZipStream:
    def __init__(self, stream, size):
        self.stream, self.size = stream, size
        self.seek, self.tell = stream.seek, stream.tell

    def read(self, length=-1):
        if length == -1:
            length = max(0, self.size - self.tell())
        require(0 <= length <= MAX_ZIP_DIRECTORY)
        return self.stream.read(length)

    def seekable(self):
        return self.stream.seekable()


class Zip:
    kind = 'zip'

    def __init__(self, stream, size):
        # Check the directory budget before ZipFile reads/allocates it. The
        # stdlib EOCD helper supports both classic ZIP and ZIP64 headers.
        self.stream = BoundedZipStream(stream, size)
        end = zipfile._EndRecData(self.stream)
        require(end and 0 <= end[zipfile._ECD_SIZE] <= min(MAX_ZIP_DIRECTORY, size) and
                0 <= end[zipfile._ECD_ENTRIES_TOTAL] <= MAX_ENTRIES and
                end[zipfile._ECD_DISK_NUMBER] == end[zipfile._ECD_DISK_START] == 0 and
                end[zipfile._ECD_ENTRIES_THIS_DISK] == end[zipfile._ECD_ENTRIES_TOTAL])
        try:
            self.archive = zipfile.ZipFile(self.stream)
        except NotImplementedError as exc:
            raise Unsafe() from exc
        try:
            self.manifest = Manifest()
            infos = self.archive.infolist()
            require(len(infos) == end[zipfile._ECD_ENTRIES_TOTAL])
            offsets = sorted(info.header_offset for info in infos)
            require(len(set(offsets)) == len(offsets) and
                    0 <= self.archive.start_dir <= size and
                    (not offsets or offsets[-1] < self.archive.start_dir))
            self.ends = dict(zip(offsets, offsets[1:] + [self.archive.start_dir]))
            for info in infos:
                name = info.orig_filename
                directory = name.endswith('/')
                mode = stat.S_IFMT(info.external_attr >> 16)
                require(mode in (0, stat.S_IFDIR if directory else stat.S_IFREG) and
                        (not info.external_attr & 0x10 or directory) and not info.flag_bits & ~0x080e and
                        info.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED) and
                        0 <= info.header_offset < size and 0 <= info.compress_size <= size and
                        (info.compress_type != zipfile.ZIP_STORED or info.compress_size == info.file_size) and
                        (not directory or info.file_size == 0))
                path = (name[:-1] if directory else name).split('/')
                self.manifest.add(tuple(path), directory, info.file_size, info)
        except BaseException:
            self.archive.close()
            raise

    def chunks(self, member):
        info = member.ref
        # ZipFile rechecks the local signature and filename. ZipExtFile can
        # stop at the advertised size, so validate the entire compressed
        # extent ourselves and reject hidden bytes past the declared size.
        self.stream.seek(info.header_offset)
        header = self.stream.read(30)
        require(len(header) == 30 and header[:4] == b'PK\x03\x04')
        flags, method = struct.unpack_from('<HH', header, 6)
        require((flags, method) == (info.flag_bits, info.compress_type) and not flags & ~0x080e)
        name_size, extra_size = struct.unpack_from('<HH', header, 26)
        start = info.header_offset + 30 + name_size + extra_size
        remaining = info.compress_size
        require(start + remaining <= self.ends[info.header_offset])
        try:
            with self.archive.open(info):
                pass
        except NotImplementedError as exc:
            raise Unsafe() from exc
        self.stream.seek(start)
        decoder = zlib.decompressobj(-15) if method == zipfile.ZIP_DEFLATED else None
        left, crc = member.size, 0
        try:
            while remaining:
                raw = self.stream.read(min(CHUNK, remaining))
                require(raw)
                remaining -= len(raw)
                while raw:
                    if decoder is not None:
                        output = decoder.decompress(raw, min(left + 1, CHUNK))
                        raw = decoder.unconsumed_tail
                        require(not decoder.unused_data)
                    else:
                        output, raw = raw, b''
                    left -= len(output)
                    require(left >= 0)
                    crc = zlib.crc32(output, crc)
                    if output:
                        yield output
            while decoder is not None and not decoder.eof:
                output = decoder.decompress(b'', min(left + 1, CHUNK))
                require(output and not decoder.unused_data)
                left -= len(output)
                require(left >= 0)
                crc = zlib.crc32(output, crc)
                yield output
        except zlib.error as exc:
            raise Unsafe() from exc
        require(left == 0 and crc == info.CRC)

    def close(self):
        self.archive.close()


def reader(stream, size):
    stream.seek(0)
    if stream.read(4) in (b'PK\x03\x04', b'PK\x05\x06', b'PK\x07\x08'):
        return Zip(stream, size)
    stream.seek(16 * SECTOR + 1)
    if stream.read(5) == b'CD001':
        return Iso(stream, size)
    raise Unrecognized()
