import unittest

import extras_veredicto as v


class Veredicto(unittest.TestCase):
    def test_titulo_y_etiquetas_dan_verde(self):
        serial = ('GNU GRUB version 2.12\n'
                  'Boot Menu\n'
                  '  Debian\n  Alpine\n  GParted\n')
        ver, rc = v.veredicto(serial, titulo='Boot Menu',
                              etiquetas=('Debian', 'Alpine', 'GParted'))
        self.assertEqual((ver, rc), ('menu_verificado', 0))

    def test_etiqueta_faltante_es_inconcluyente(self):
        serial = 'Boot Menu\n  Debian\n  Alpine\n'
        ver, rc = v.veredicto(serial, titulo='Boot Menu', etiquetas=('Debian', 'GParted'))
        self.assertEqual(rc, 3)
        self.assertIn('GParted', ver)

    def test_titulo_incompleto_no_es_evidencia(self):
        ver, rc = v.veredicto('Boot Men\n  Debian\n', titulo='Boot Menu',
                              etiquetas=('Debian',))
        self.assertEqual((ver, rc), ('sin_evidencia_en_plazo', 3))

    def test_escapes_ansi_no_rompen_el_match(self):
        serial = 'Boot \x1b[1;31mMenu\x1b[0m\n  \x08Debian\n  Alpine\n'
        ver, rc = v.veredicto(serial, titulo='Boot Menu', etiquetas=('Debian', 'Alpine'))
        self.assertEqual((ver, rc), ('menu_verificado', 0))

    def test_rescue_y_pxe_y_panic_son_negativos(self):
        for serial in ('grub rescue>', 'PXE-E7B: Media removed',
                       'Boot failed: iPXE', 'Kernel panic - not syncing',
                       'no bootable device'):
            ver, rc = v.veredicto(serial, titulo='Boot Menu', etiquetas=('Debian',))
            self.assertEqual((ver, rc), ('fallo_de_arranque', 1), serial)

    def test_marca_conserva_semantica_qemu(self):
        ver, rc = v.veredicto('[ 0.0] Linux version 6.9', marca=r'Linux version')
        self.assertEqual((ver, rc), ('arranque_verificado', 0))

    def test_serial_vacio_es_inconcluyente(self):
        self.assertEqual(v.veredicto('', titulo='Boot Menu'), ('sin_evidencia_en_plazo', 3))
