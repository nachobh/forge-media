"""Opt-in real DOS/GPT, private loops only."""
import os
import unittest
from fixtures_loop_m3 import LoopM3


@unittest.skipUnless(os.environ.get('FORJA_LOOP') == '1', 'requires FORJA_LOOP=1')
class LoopTablas(LoopM3):
    def test_dos_64m(self):
        self.check_worker('dos')

    def test_gpt_64m(self):
        self.check_worker('gpt')

    def test_fat32_ext2_ampliado(self):
        self.check_worker('formats')
