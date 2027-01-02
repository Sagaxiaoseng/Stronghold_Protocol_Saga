"""详情读错字时，仅允许独有双盟约和两个短框同时指向青枳。"""
import unittest
from unittest.mock import Mock

import numpy as np

from stronghold.live.live_vision import Vision


class QingzhiTest(unittest.TestCase):
    def setUp(self):
        self.img = np.full((720, 1152, 3), 255, np.uint8)
        self.vision = Vision(Mock())
        self.words = {
            (11,214,161,241): ("青积", .925),
            (8,212,60,244): ("青枳", .913),
            (6,210,63,243): ("青枳", .891),
            (161,303,222,327): ("坚守", .976),
            (218,303,276,327): ("迅捷", 1.0),
        }
        self.vision.text = lambda img, box: self.words[box]

    def test_full_row_misread(self):
        self.assertEqual(self.vision.detail_name(self.img), "青枳")

    def test_no_approximate_match(self):
        for key, (name, value) in self.words.copy().items():
            for bad in [(name, .42), ("不明", value)]:
                with self.subTest(key=key, bad=bad):
                    self.words[key] = bad
                    with self.assertRaises(ValueError):
                        self.vision.detail_name(self.img)
                    self.words[key] = (name, value)

