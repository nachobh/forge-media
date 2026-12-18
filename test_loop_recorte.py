"""Opt-in bounded formatting with an exterior sentinel."""
import os
import unittest
from fixtures_loop_m3 import LoopM3


@unittest.skipUnless(os.environ.get('FORJA_LOOP') == '1', 'requires FORJA_LOOP=1')
class LoopRecorte(LoopM3):
    def test_prefijo_centinela_tabla(self):
        self.check_worker('prefix')
