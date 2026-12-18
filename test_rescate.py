import json
from types import SimpleNamespace
from unittest import mock
import extras_rescate as rescue
from fixtures_m1 import Banco, SIZE


class Rescate(Banco):
    def setUp(self):
        super().setUp()
        self.out = self.root / 'clone.img'
        self.map = self.root / 'rescue.map'
        self.opts = ('--salida', str(self.out), '--mapa', str(self.map))

    def fake_run(self, argv, size):
        if 'ddrescue' == argv[0]:
            with open(argv[-3], 'rb') as src, open(argv[-2], 'r+b') as dst:
                while True:
                    data = src.read(1024 * 1024)
                    if not data:
                        break
                    dst.write(data)
            self.map.write_text('0x0 + 1\n0x0 0x4000000 +\n')
        return SimpleNamespace(returncode=0, stdout='', stderr='')

    def test_completo_y_reanudado(self):
        with open(self.image, 'r+b') as f:
            f.write(b'known fixture')
        with mock.patch.object(rescue, 'disponible', side_effect=lambda n: n), mock.patch.object(rescue, 'ejecutar', side_effect=self.fake_run):
            rc, data, _ = self.data(rescue, 'clonar', *self.opts)
            self.assertEqual(rc, 0, data)
            self.assertTrue(data['matches'])
            self.map.write_text('0x0 ? 1\n0x0 0x1000000 +\n0x1000000 0x3000000 ?\n')
            rc, data, _ = self.data(rescue, 'clonar', *self.opts)
            self.assertEqual(rc, 0, data)
        self.assertTrue(rescue.mapa_completo(self.map, SIZE))

    def test_mapa_parcial_aunque_tamano_correcto(self):
        def partial(argv, size):
            self.map.write_text('0x0 ? 1\n0x0 0x1000000 +\n0x1000000 0x3000000 ?\n')
            return SimpleNamespace(returncode=0)
        with mock.patch.object(rescue, 'disponible', side_effect=lambda n: n), mock.patch.object(rescue, 'ejecutar', side_effect=partial):
            rc, data, _ = self.data(rescue, 'clonar', *self.opts)
        self.assertEqual(rc, 3)
        self.assertFalse(data['complete'])
        self.assertEqual(self.out.stat().st_size, SIZE)

    def test_hash_alterado(self):
        def bad(argv, size):
            result = self.fake_run(argv, size)
            if argv[0] == 'ddrescue':
                with open(self.out, 'r+b') as f:
                    f.write(b'X')
            return result
        with mock.patch.object(rescue, 'disponible', side_effect=lambda n: n), mock.patch.object(rescue, 'ejecutar', side_effect=bad):
            self.assertEqual(self.call(rescue, 'clonar', *self.opts)[0], 1)

    def test_ausencia_paquete_y_dry_run(self):
        with mock.patch.object(rescue, 'disponible', return_value=None):
            rc, _, err = self.call(rescue, 'clonar', *self.opts)
            self.assertEqual(rc, 2)
            self.assertIn('gddrescue', err)
            self.assertEqual(self.call(rescue, 'clonar', *self.opts, '--dry-run')[0], 0)
        self.assertFalse(self.out.exists())
        self.assertFalse(self.map.exists())

    def test_reanudacion_ajena_y_alias(self):
        with mock.patch.object(rescue, 'disponible', side_effect=lambda n: n), mock.patch.object(rescue, 'ejecutar', side_effect=self.fake_run):
            self.assertEqual(self.call(rescue, 'clonar', *self.opts)[0], 0)
            with open(self.image, 'r+b') as f:
                f.write(b'new identity')
            self.assertEqual(self.call(rescue, 'clonar', *self.opts)[0], 2)
        self.assertEqual(self.call(rescue, 'clonar', '--salida', str(self.image), '--mapa', str(self.map))[0], 2)
        self.assertEqual(self.call(rescue, 'clonar')[0], 2)

    def test_mapa_huecos_solapes_y_fuera_de_rango(self):
        for text in ('0x0 0x4000001 +\n', '0x1 0x3ffffff +\n', '0x0 0x2000000 +\n0x1 0x2000000 +\n'):
            self.map.write_text(text)
            self.assertFalse(rescue.mapa_completo(self.map, SIZE))
