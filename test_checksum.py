import hashlib
from unittest import mock
import extras_analisis as cli
import extras_inspeccion as engine
from fixtures_m1 import Banco


class Checksum(Banco):
    def test_prefijo_y_hash_alterado(self):
        with open(self.image, 'r+b') as f:
            f.write(b'abc')
        expected = hashlib.sha256(b'abc').hexdigest()
        rc, data, _ = self.data(cli, 'checksum', '--bytes', '3', '--esperar', expected)
        self.assertEqual(rc, 0)
        self.assertTrue(data['matches'])
        self.assertEqual(data['sha256'], expected)
        rc, data, _ = self.data(cli, 'checksum', '--bytes', '3', '--esperar', '0' * 64)
        self.assertEqual(rc, 1)
        self.assertFalse(data['matches'])

    def test_uso_y_plan(self):
        for options in (('--bytes', '0'), ('--bytes', '-1'), ('--esperar', 'wrong'),
                        ('--esperar', ''), ('--esperar', '0' * 64 + '\n'), ('--imagen', '')):
            self.assertEqual(self.call(cli, 'checksum', *options)[0], 2)
        with mock.patch.object(engine, 'abrir', side_effect=AssertionError):
            rc, out, _ = self.call(cli, 'checksum', '--dry-run')
        self.assertEqual(rc, 0)
        self.assertTrue(out.startswith('Plan: '))

    def test_lectura_incompleta(self):
        with mock.patch.object(engine, 'sha', side_effect=ValueError('short_read')):
            self.assertEqual(self.call(cli, 'checksum')[0], 3)

    def test_cambio_identidad(self):
        import extras_comun as common
        original = common.identidad
        calls = []
        def changed(st):
            calls.append(1)
            value = original(st)
            return value if len(calls) == 1 else value[:-1] + (-1,)
        with mock.patch.object(common, 'identidad', side_effect=changed):
            self.assertEqual(self.call(cli, 'checksum')[0], 2)
