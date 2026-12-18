"""Synthetic hybrid mirrors are inspected, never published or created."""
import struct
from fixtures_m1 import Banco, SIZE, gpt
from extras_tablas import disenar_tabla


class Hibrido(Banco):
    def hybrid(self, sector=512, start=2048, length=2048, kind=0x0c):
        gpt(self.image, sector)
        with open(self.image, 'r+b') as f:
            # Protective entry covers the leading metadata, mirror is separate.
            f.seek(458)
            f.write(struct.pack('<I', 2047))
            entry = bytearray(16)
            entry[4] = kind
            struct.pack_into('<II', entry, 8, start, length)
            f.seek(462)
            f.write(entry)

    def design(self, sector=512):
        with open(self.image, 'rb') as f:
            return disenar_tabla(f, SIZE, sector)

    def test_exact_mirror_is_not_extended(self):
        self.hybrid()
        result = self.design()
        self.assertEqual(result['errors'], [])
        self.assertEqual(result['table'], 'hybrid')
        self.assertEqual(result['mirrors'][0]['start'], 2048)
        self.assertEqual(result['partitions'][0]['index'], 1)
        self.assertTrue(result['experimental'])
        self.assertEqual(result['script'], '')

    def test_4kn_mirror(self):
        self.hybrid(4096)
        self.assertEqual(self.design(4096)['errors'], [])

    def test_mirror_start_or_length_divergence(self):
        for start, length in ((2049, 2048), (2048, 2047)):
            self.hybrid(start=start, length=length)
            result = self.design()
            self.assertIn('hybrid_divergence', result['errors'])
            self.assertEqual(result['script'], '')

    def test_extended_cannot_be_a_mirror(self):
        self.hybrid(kind=0x0f)
        self.assertIn('hybrid_divergence', self.design()['errors'])

    def test_duplicate_mirror_rejected(self):
        self.hybrid()
        with open(self.image, 'r+b') as f:
            f.seek(462)
            entry = f.read(16)
            f.seek(478)
            f.write(entry)
        self.assertIn('hybrid_divergence', self.design()['errors'])

    def test_bad_secondary_blocks_even_matching_mirror(self):
        self.hybrid()
        with open(self.image, 'r+b') as f:
            f.seek(SIZE - 512 + 16)
            f.write(b'\xff')
        self.assertIn('gpt_header_crc', self.design()['errors'])
