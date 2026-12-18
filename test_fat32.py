from types import SimpleNamespace
from unittest import mock
import extras_rescate as rescue
from fixtures_m1 import Banco, fat


class Fat32(Banco):
    def test_dwin_verificacion_sin_montar(self):
        payload = fat(self.image)
        rc, data, _ = self.data(rescue, 'fat32')
        self.assertEqual(rc, 0, data)
        self.assertEqual(data['hidden_sectors'], 8192)
        self.assertEqual(data['files'][0]['path'], 'DWIN_SET/CONFIG.CFG')
        self.assertEqual(data['files'][0]['bytes'], len(payload))

    def test_dwin_extraccion_doble_y_origen_intacto(self):
        import hashlib
        payload = fat(self.image)
        with open(self.image, 'rb') as f:
            before = rescue.sha(f, self.image.stat().st_size)
        out = self.root / 'files'
        commands = []
        def copy(argv, size):
            commands.append(argv)
            from pathlib import Path
            Path(argv[-1]).write_bytes(payload)
            return SimpleNamespace(returncode=0)
        with mock.patch.object(rescue, 'disponible', return_value='mcopy'), mock.patch.object(rescue, 'ejecutar', side_effect=copy):
            rc, data, _ = self.data(rescue, 'fat32', '--salida', str(out))
        self.assertEqual(rc, 0, data)
        self.assertEqual((out / 'DWIN_SET/CONFIG.CFG').read_bytes(), payload)
        self.assertEqual(commands[0][3], str(self.image) + '@@0')
        with open(self.image, 'rb') as f:
            self.assertEqual(rescue.sha(f, self.image.stat().st_size), before)

    def test_fat_divergente_rechazada_antes_de_extraer(self):
        fat(self.image, divergent=True)
        with mock.patch.object(rescue, 'ejecutar', side_effect=AssertionError):
            rc, data, _ = self.data(rescue, 'fat32', '--salida', str(self.root / 'out'))
        self.assertEqual(rc, 1)
        self.assertEqual(data['reason'], 'fat32_divergent')
        self.assertFalse((self.root / 'out').exists())

    def test_cadena_ciclica(self):
        import struct
        fat(self.image)
        with open(self.image, 'r+b') as f:
            for sector in (32, 160):
                f.seek(sector * 512 + 4 * 4)
                f.write(struct.pack('<I', 4))
        self.assertEqual(self.call(rescue, 'fat32')[0], 1)

    def test_copia_boot_y_fsinfo_divergentes(self):
        for offset in (6 * 512 + 3, 7 * 512):
            fat(self.image)
            with open(self.image, 'r+b') as f:
                f.seek(offset)
                f.write(b'X')
            self.assertEqual(self.call(rescue, 'fat32')[0], 1)

    def test_ausencia_mtools_y_plan_sin_efectos(self):
        fat(self.image)
        out = self.root / 'out'
        with mock.patch.object(rescue, 'disponible', return_value=None):
            rc, _, err = self.call(rescue, 'fat32', '--salida', str(out))
            self.assertEqual(rc, 2)
            self.assertIn('mtools', err)
            with mock.patch.object(rescue, 'abrir', side_effect=AssertionError):
                self.assertEqual(self.call(rescue, 'fat32', '--salida', str(out), '--dry-run')[0], 0)
        self.assertFalse(out.exists())

    def test_lfn_valido_y_checksum_roto(self):
        import struct
        for broken in (False, True):
            fat(self.image)
            offset = (32 + 256) * 512 + 4096
            with open(self.image, 'r+b') as f:
                f.seek(offset)
                short = f.read(32)
                checksum = 0
                for byte in short[:11]:
                    checksum = (((checksum & 1) << 7) + (checksum >> 1) + byte) & 255
                record = bytearray(32)
                record[0], record[11], record[13] = 0x41, 15, checksum ^ int(broken)
                name = 'Config é.cfg'.encode('utf-16le') + b'\0\0'
                name += b'\xff\xff' * ((26 - len(name)) // 2)
                record[1:11], record[14:26], record[28:32] = name[:10], name[10:22], name[22:26]
                f.seek(offset)
                f.write(record + short + b'\0' * 32)
            rc, data, _ = self.data(rescue, 'fat32')
            self.assertEqual(rc, 1 if broken else 0, data)
            if not broken:
                self.assertEqual(data['files'][0]['path'], 'DWIN_SET/Config é.cfg')

    def test_salida_erronea_e_io_inconcluyente(self):
        fat(self.image)
        def copy(argv, size):
            from pathlib import Path
            Path(argv[-1]).write_bytes(b'wrong')
            return SimpleNamespace(returncode=0)
        with mock.patch.object(rescue, 'disponible', return_value='mcopy'), mock.patch.object(rescue, 'ejecutar', side_effect=copy):
            self.assertEqual(self.call(rescue, 'fat32', '--salida', str(self.root / 'out'))[0], 1)
        with mock.patch.object(rescue, 'abrir', side_effect=OSError('injected EIO')):
            self.assertEqual(self.call(rescue, 'fat32')[0], 3)
