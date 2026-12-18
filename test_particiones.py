"""M3 table bank: sparse private files, no devices or host discovery."""
import io
import struct
import uuid
import zlib
from unittest import mock

from fixtures_m1 import Banco, SIZE, dos, gpt
from extras_tablas import disenar_tabla


class Tablas(Banco):
    def design(self, sector=512, size=SIZE):
        with open(self.image, 'rb') as f:
            return disenar_tabla(f, size, sector)

    def put(self, offset, data):
        with open(self.image, 'r+b') as f:
            f.seek(offset)
            f.write(data)

    def test_dos_reproducible_no_write(self):
        dos(self.image)
        with open(self.image, 'rb') as f:
            before = f.read(512)
        a, b = self.design(), self.design()
        self.assertEqual(a, b)
        self.assertEqual(a['errors'], [])
        self.assertEqual(a['mode'], 'disenar')
        self.assertIn('1 : start=2048, size=65536, type=0c', a['script'])
        with open(self.image, 'rb') as f:
            self.assertEqual(before, f.read(512))

    def test_empty_primary_slots_logicals_start_at_five(self):
        dos(self.image, extended=True)
        result = self.design()
        self.assertEqual(result['errors'], [])
        self.assertEqual([p['index'] for p in result['partitions']], [1, 5])
        self.assertEqual(result['partitions'][1]['start'], 2111)
        self.assertFalse(result['partitions'][1]['aligned_mib'])
        self.assertIn('5 : start=2111', result['script'])

    def test_second_ebr_relative_to_extended_base(self):
        dos(self.image, extended=True)
        self.put(2048 * 512 + 466, bytes([15]))
        self.put(2048 * 512 + 470, struct.pack('<II', 8192, 8192))
        e = bytearray(512)
        e[450] = 0x83
        struct.pack_into('<II', e, 454, 63, 4096)
        e[510:] = b'\x55\xaa'
        self.put(10240 * 512, e)
        data = self.design()
        self.assertEqual(data['errors'], [])
        self.assertEqual([(p['index'], p['start']) for p in data['partitions']],
                         [(1, 2048), (5, 2111), (6, 10303)])

    def test_logical_containment(self):
        dos(self.image, extended=True)
        self.put(2048 * 512 + 454, struct.pack('<II', 63, 65536))
        result = self.design()
        self.assertIn('logical_containment', result['errors'])
        self.assertEqual(result['script'], '')

    def test_primary_overlap_concrete_range(self):
        dos(self.image)
        e = bytearray(16)
        e[4] = 0x83
        struct.pack_into('<II', e, 8, 4096, 100)
        self.put(462, e)
        result = self.design()
        self.assertIn({'code': 'partition_overlap', 'indices': [1, 2],
                       'start': 4096, 'end': 4196}, result['details'])
        self.assertEqual(result['script'], '')

    def test_ebr_covered_by_logical(self):
        self.test_second_ebr_relative_to_extended_base()
        self.put(2048 * 512 + 458, struct.pack('<I', 10000))
        result = self.design()
        self.assertIn('ebr_overlap', result['errors'])
        self.assertIn('partition_overlap', result['errors'])

    def test_ebr_cycle(self):
        self.test_second_ebr_relative_to_extended_base()
        e = bytearray(16)
        e[4] = 0x0f
        struct.pack_into('<II', e, 8, 8192, 8192)
        self.put(10240 * 512 + 462, e)
        self.assertIn('ebr_cycle', self.design()['errors'])

    def test_ebr_bad_signature_and_link(self):
        dos(self.image, extended=True)
        self.put(2048 * 512 + 510, b'xx')
        self.assertIn('ebr_signature', self.design()['errors'])
        dos(self.image, extended=True)
        self.put(2048 * 512 + 466, b'\x83')
        self.assertIn('ebr_link', self.design()['errors'])

    def test_4kn_dos_and_logical(self):
        dos(self.image, sector=4096, extended=True)
        # Resize container to fit this 64 MiB image in logical 4K sectors.
        self.put(454, struct.pack('<II', 256, 8192))
        with open(self.image, 'rb') as f:
            f.seek(2048 * 4096)
            ebr = f.read(512)
        self.put(256 * 4096, ebr)
        data = self.design(4096)
        self.assertEqual(data['errors'], [])
        self.assertEqual(data['partitions'][1]['start_bytes'], 319 * 4096)
        self.assertIn('sector-size: 4096', data['script'])

    def test_gpt_both_sector_sizes(self):
        for sector in (512, 4096):
            gpt(self.image, sector)
            result = self.design(sector)
            self.assertEqual(result['errors'], [])
            self.assertEqual(result['table'], 'gpt')
            self.assertIn('uuid=02020202-0202-0202-0202-020202020202', result['script'])
            self.assertEqual(result['gpt']['last_usable'], SIZE // sector - 16384 // sector - 2)

    def test_guid_little_endian_and_name_escape(self):
        gpt(self.image)
        kind = uuid.UUID('c12a7328-f81f-11d2-ba4b-00a0c93ec93b')
        self.put(1024, kind.bytes_le)
        self.put((SIZE // 512 - 33) * 512, kind.bytes_le)
        self.recrc()
        data = self.design()
        self.assertEqual(data['errors'], [])
        self.assertIn('type=' + str(kind), data['script'])

    def recrc(self, edit_header=None):
        """Recalculate both metadata CRCs after deliberate fixture mutations."""
        with open(self.image, 'r+b') as f:
            for lba in (1, SIZE // 512 - 1):
                f.seek(lba * 512)
                h = bytearray(f.read(512))
                if edit_header:
                    edit_header(h)
                loc, count, width = struct.unpack_from('<QII', h, 72)
                f.seek(loc * 512)
                entries = f.read(count * width)
                struct.pack_into('<I', h, 88, zlib.crc32(entries) & 0xffffffff)
                struct.pack_into('<I', h, 16, 0)
                struct.pack_into('<I', h, 16, zlib.crc32(h[:92]) & 0xffffffff)
                f.seek(lba * 512)
                f.write(h)

    def test_crc_primary_and_secondary_header_and_arrays(self):
        for offset, code in ((512 + 16, 'gpt_header_crc'),
                             (SIZE - 512 + 16, 'gpt_header_crc'),
                             (1024, 'gpt_entries_crc'),
                             (SIZE - 33 * 512, 'gpt_entries_crc')):
            gpt(self.image)
            self.put(offset, b'\xff')
            result = self.design()
            self.assertIn(code, result['errors'])
            self.assertEqual(result['script'], '')

    def test_reservations_even_with_correct_crc(self):
        gpt(self.image)
        self.recrc(lambda h: struct.pack_into('<Q', h, 40, 2))
        self.assertIn('gpt_reservations', self.design()['errors'])
        gpt(self.image)
        self.recrc(lambda h: struct.pack_into('<Q', h, 48, SIZE // 512 - 2))
        self.assertIn('gpt_reservations', self.design()['errors'])

    def test_secondary_disagreement_correct_crcs(self):
        gpt(self.image)
        self.put(SIZE - 512 + 56, b'\x44' * 16)
        self.recrc()
        self.assertIn('gpt_disagreement', self.design()['errors'])

    def test_bad_geometry_and_truncation(self):
        for size, sector in ((SIZE - 1, 512), (SIZE, 1024), (True, 512)):
            self.assertIn('invalid_geometry', disenar_tabla(io.BytesIO(), size, sector)['errors'])
        self.assertIn('table_read_error', disenar_tabla(io.BytesIO(b'x'), SIZE, 512)['errors'])

    def test_name_and_attrs_escaped(self):
        gpt(self.image)
        name = 'EFI "test"\\ñ'
        for offset in (1024, SIZE - 33 * 512):
            self.put(offset + 48, struct.pack('<Q', 5 | (1 << 60)))
            self.put(offset + 56, name.encode('utf-16-le'))
        self.recrc()
        data = self.design()
        self.assertEqual(data['errors'], [])
        self.assertEqual(data['partitions'][0]['name'], name)
        self.assertIn('RequiredPartition,LegacyBIOSBootable,GUID:60', data['script'])
        self.assertIn(r'\x22test\x22\x5c\xc3\xb1', data['script'])

    def test_no_external_processes(self):
        gpt(self.image)
        with mock.patch('subprocess.Popen', side_effect=AssertionError('external process')):
            self.assertEqual(self.design()['errors'], [])
