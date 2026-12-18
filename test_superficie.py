import errno
import io
from unittest import mock
import extras_analisis as cli
import extras_inspeccion as engine
from fixtures_m1 import Banco, SIZE


class Superficie(Banco):
    def test_sana_no_certifica_capacidad(self):
        rc, data, _ = self.data(cli, 'superficie')
        self.assertEqual(rc, 0)
        self.assertEqual(data['read_bytes'], SIZE)
        self.assertFalse(data['proves_capacity'])

    def test_lectura_corta(self):
        data, rc = engine.barrer(io.BytesIO(b'a' * 513), 1024, 512)
        self.assertEqual(rc, 3)
        self.assertEqual(data['errors'][0]['kind'], 'short')
        self.assertEqual(data['read_bytes'], 512)

    def test_eio_negativo_y_otro_error_inconcluyente(self):
        for err, expected in ((errno.EIO, 1), (errno.ENODEV, 3)):
            stream = mock.Mock()
            stream.read.side_effect = OSError(err, 'injected')
            data, rc = engine.barrer(stream, SIZE)
            self.assertEqual(rc, expected)
            self.assertEqual(stream.read.call_count, 1)

    def test_plan_sin_abrir(self):
        with mock.patch.object(engine, 'abrir', side_effect=AssertionError):
            rc, out, _ = self.call(cli, 'superficie', '--dry-run')
        self.assertEqual(rc, 0)
        self.assertIn('Plan: ', out)

    def test_uso_bytes_rechazado(self):
        self.assertEqual(self.call(cli, 'superficie', '--bytes', '512')[0], 2)
