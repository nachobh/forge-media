"""Opt-in resize2fs UUID/boot preservation on private loops."""
import os
import unittest
from fixtures_loop_m3 import LoopM3


@unittest.skipUnless(os.environ.get('FORJA_LOOP') == '1', 'requires FORJA_LOOP=1')
class LoopExt4(LoopM3):
    def test_reducir_ampliar_uuid_arranque(self):
        self.check_worker('resize')
