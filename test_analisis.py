import json
from types import SimpleNamespace
from unittest import mock
import extras_inspeccion as engine
import extras_analisis as cli
from fixtures_m1 import Banco, dos, gpt, SIZE


class Analisis(Banco):
    def inspect(self):
        with mock.patch.object(engine, 'disponible', return_value=None):
            return self.data(cli, 'analizar')

    def test_dos_y_ebr(self):
        dos(self.image, extended=True)
        rc, data, _ = self.inspect()
        self.assertEqual(rc, 0)
        self.assertEqual(data['table'], 'dos')
        self.assertEqual(data['partitions'][1]['start'], 2111)

    def test_gpt_512_y_4096(self):
        for sector in (512, 4096):
            gpt(self.image, sector)
            with mock.patch.object(engine, 'disponible', return_value=None):
                rc, data, _ = self.data(cli, 'analizar', '--sector', str(sector))
            self.assertEqual(rc, 0, data)
            self.assertTrue(data['gpt_primary']['valid'])
            self.assertTrue(data['gpt_secondary']['valid'])

    def test_crc_roto_primario_y_secundario(self):
        for offset in (512 + 56, SIZE - 512 + 56):
            gpt(self.image)
            with open(self.image, 'r+b') as f:
                f.seek(offset)
                f.write(b'X')
            rc, data, _ = self.inspect()
            self.assertEqual(rc, 1)
            self.assertIn('gpt_crc_or_geometry', data['errors'])

    def test_hibrido_divergente(self):
        gpt(self.image)
        import struct
        with open(self.image, 'r+b') as f:
            f.seek(466)
            f.write(b'\x0c')
            f.seek(470)
            f.write(struct.pack('<II', 2049, 2048))
        rc, data, _ = self.inspect()
        self.assertEqual(rc, 1)
        self.assertEqual(data['table'], 'hybrid')
        self.assertIn('hybrid_divergence', data['errors'])

    def test_lsblk_json_moderno_y_legacy(self):
        expected = [{'name': 'own', 'size': 67108864, 'children': []}]
        modern = '{"blockdevices":[{"name":"own","size":67108864}]}'
        legacy = 'NAME="own" SIZE="67108864"'
        self.assertEqual(engine.parse_lsblk(modern), expected)
        self.assertEqual(engine.parse_lsblk(legacy, True), expected)

    def test_lsblk_fallback_real_del_despacho_con_doble(self):
        import contextlib
        import io
        dos(self.image)
        args = SimpleNamespace(dispositivo='/dev/forja-fixture', ruta=str(self.image), sector=512, modo='analizar', json=True)
        commands = []
        def execute(argv, size):
            commands.append(argv)
            if '-J' in argv:
                return SimpleNamespace(returncode=1, stdout='')
            return SimpleNamespace(returncode=0, stdout='NAME="own" SIZE="67108864" TYPE="loop"')
        output = io.StringIO()
        with mock.patch.object(engine, 'disponible', side_effect=lambda n: 'lsblk' if n == 'lsblk' else None), mock.patch.object(engine, 'ejecutar', side_effect=execute), mock.patch.object(engine, 'abrir', side_effect=lambda a: open(self.image, 'rb')), contextlib.redirect_stdout(output):
            self.assertEqual(engine.analizar(args, SIZE), 0)
        self.assertEqual(len(commands), 2)
        self.assertIn('-J', commands[0])
        self.assertIn('-P', commands[1])
        self.assertEqual(commands[1][-1], str(self.image))
        self.assertEqual(json.loads(output.getvalue())['external']['lsblk'][0]['size'], SIZE)

    def test_dobles_solo_destino_y_discrepancia(self):
        dos(self.image)
        commands = []
        def run(argv, size):
            commands.append(argv)
            if argv[0] == 'sfdisk':
                return SimpleNamespace(returncode=0, stdout=json.dumps({'partitiontable': {'label': 'gpt'}}))
            return SimpleNamespace(returncode=0, stdout='TYPE=vfat\n' if argv[0] == 'blkid' else 'DOS')
        with mock.patch.object(engine, 'disponible', side_effect=lambda n: n), mock.patch.object(engine, 'ejecutar', side_effect=run):
            rc, data, _ = self.data(cli, 'analizar')
        self.assertEqual(rc, 3)
        self.assertEqual(data['signatures'], [{'TYPE': 'vfat'}])
        self.assertTrue(all(c[-1] == str(self.image) for c in commands))
        self.assertNotIn('lsblk', [c[0] for c in commands])

    def test_plan_no_lectura_ni_comandos(self):
        with mock.patch.object(engine, 'abrir', side_effect=AssertionError), mock.patch.object(engine, 'ejecutar', side_effect=AssertionError):
            rc, out, _ = self.call(cli, 'analizar', '--dry-run')
        self.assertEqual(rc, 0)
        self.assertTrue(out.startswith('Plan: '))

    def test_enlace_y_sin_destino(self):
        link = self.root / 'alias'
        link.symlink_to(self.image)
        with self.assertRaises(SystemExit) as exc:
            cli.main(['analizar'])
        self.assertEqual(exc.exception.code, 2)
        rc, _, _ = self.call(cli, 'analizar', '--imagen', str(link))
        self.assertEqual(rc, 2)

    def test_truncada_inconcluyente(self):
        with mock.patch.object(engine, 'abrir', side_effect=OSError('short')):
            rc, _, _ = self.call(cli, 'analizar')
        self.assertEqual(rc, 3)
