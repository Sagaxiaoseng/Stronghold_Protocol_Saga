"""冰面第一整备格与等级牌的辨别。所有图块均为人工构造。"""
import unittest

import numpy as np

from stronghold.live.trade_receipt import open_slots


class IceBench(unittest.TestCase):
    def setUp(self):
        self.frame = np.full((720,1152,3), 196, np.uint8)
        self.frame[446:486,138:178] = (154,110,68)
        self.icon = self.frame[403:418,124:139]
        self.icon[:] = 74
        row,col = np.indices((15,15))
        self.icon[col >= 7 + row // 2] = 205

    def test_empty_left_corner_is_not_a_badge(self):
        self.assertEqual(open_slots(self.frame,1), set())
        self.assertEqual(open_slots(self.frame,13), set())

    def test_central_numeral_preserves_real_occupant(self):
        self.icon[3:12,7:9] = 198
        self.assertEqual(open_slots(self.frame,1), {1})

    def test_occupied_or_uncertain_base_not_filtered(self):
        self.frame[446:486,138:163] = (30,30,30)
        self.assertEqual(open_slots(self.frame,2), {1})

    def test_boss_shadow_requires_ice_and_no_badge(self):
        icon = self.frame[403:418,162:177]
        icon[:] = 72
        icon[:9,8:] = 116
        self.assertEqual(open_slots(self.frame,14), {1})
        self.frame[446:486,176:216] = (185,149,112)
        for r in (14,15):
            self.assertEqual(open_slots(self.frame,r), set())
        icon[3:12,7:9] = 198
        self.assertEqual(open_slots(self.frame,14), {1})
        icon[3:12,7:9] = 72
        self.frame[446:486,176:190] = 42
        self.assertEqual(open_slots(self.frame,14), {1})

    def test_other_slots_and_regular_ice_pattern_on_boss_are_unchanged(self):
        for n in (14,15):
            self.frame[403:418,162:177] = self.icon
            self.frame[446:486,176:216] = (154,110,68)
            self.assertIn(1,open_slots(self.frame,n))
        self.frame[403:418,201:216] = self.icon
        self.frame[446:486,215:255] = (154,110,68)
        self.assertIn(2,open_slots(self.frame,5))
