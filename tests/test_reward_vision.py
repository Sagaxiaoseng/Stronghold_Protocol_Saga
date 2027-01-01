"""免费三选一与原店回执，测试仅用合成像素和本地存档。"""
import unittest
from unittest.mock import Mock

import numpy as np

from stronghold.live.reward_vision import refine_reward, reward_state
from stronghold.paths import LOCAL, MAA_MODELS, MAA_PACKAGES


def reward_frame():
    im = np.zeros((720, 1152, 3), np.uint8)
    im[553:560, 1054:1074] = (0, 180, 240)
    im[444:450, 1020:1110] = 200
    im[500:521, 961:997] = 50
    im[501:509, 963:976] = 200
    im[497:517, 1080:1127] = 120
    im[502:512, 1095:1105] = 45
    for x in (704, 835, 966):
        im[559:571, x-5:x+6] = (180, 220, 25)
        im[561:569, x-3:x+4] = 0
        im[676:695, x-67:x+20] = 220
    return im


class RewardWindow(unittest.TestCase):
    def test_three_hollow_zeroes_and_disabled_controls(self):
        im = reward_frame()
        self.assertEqual(reward_state(im), "reward")
        self.assertEqual(reward_state(im.repeat(2, 0).repeat(2, 1)), "reward")
        for box in [(559, 571, 830, 841), (497, 517, 1080, 1127), (500, 521, 961, 997),
                    (442, 465, 1013, 1149), (550, 578, 1035, 1118), (676, 695, 899, 986)]:
            with self.subTest(missing=box):
                test = im.copy()
                y, bottom, x, right = box
                test[y:bottom, x:right] = 0
                self.assertEqual(reward_state(test), "unknown")
        im[562:567, 833:837] = (180, 220, 25)
        self.assertEqual(reward_state(im), "unknown")

    def test_conflict_then_broke_shop(self):
        im = reward_frame()
        im[488:519, 903:954] = (170, 70, 20)
        im[500:521, 961:997] = (135, 85, 70)
        self.assertEqual(reward_state(im), "unknown")
        im[559:571, 698:973] = 0
        self.assertEqual(reward_state(im), "shop")

    def test_unsupported_frames_fail_closed(self):
        for im in [None, np.zeros((0, 0, 3), np.uint8), np.zeros((720, 1280, 3), np.uint8),
                   np.zeros((720, 1152), np.uint8), np.zeros((720, 1152, 3), np.uint8)]:
            self.assertEqual(reward_state(im), "unknown")

    def test_name_requires_two_reads_matching_tier_and_all_bonds(self):
        for level, raw, repeat, bond, expected in [
            (4, "Mon3t", "Mon3t", "协防干员", "Mon3tr"),
            (4, "Mon3t", "引星", "协防干员", None),
            (5, "Mon3t", "Mon3t", "协防干员", None),
            (4, "Mon3t", "Mon3t", "灵巧", None),
            (4, "确认购买", "Mon3t", "协防干员", None),
        ]:
            with self.subTest(level=level, raw=raw, repeat=repeat, bond=bond):
                reader = Mock()
                reader.line.side_effect = [(raw, .99), (repeat, .98), (bond, .99)]
                card = dict(slot=4, kind="operator", raw=raw)
                obs = dict(screen="shop", level=level, store=[{}, {}, {}, card, {}, {}],
                           issues=["商店第 4 格未确认", "费用未确认"])
                refine_reward(reader, reward_frame(), obs)
                self.assertEqual(card.get("name"), expected)
                self.assertEqual("商店第 4 格未确认" in obs["issues"], expected is None)
                self.assertIn("费用未确认", obs["issues"])

    def test_single_character_requires_three_matching_rows(self):
        for top, expected in [("卡西米尔", "锏"), ("炎", None)]:
            reader = Mock()
            reader.line.side_effect = [("铜", .92), ("莱塔尼亚", .99), ("谢拉格", .99), (top, .99)]
            card = dict(slot=6, kind="operator", raw="铜", score=.95)
            obs = dict(screen="shop", level=5, store=[{}, {}, {}, {}, {}, card],
                       issues=["商店第 6 格未确认"])
            refine_reward(reader, reward_frame(), obs)
            self.assertEqual(card.get("name"), expected)


ARCHIVE = LOCAL / "实战接管" / "20261228_032408_e_qj_4pj" / "记录"


@unittest.skipUnless(ARCHIVE.is_dir(), "本机未保留该局记录")
class RewardArchive(unittest.TestCase):
    def frame(self, stamp):
        from stronghold.live.live import load_image
        path = next(ARCHIVE.glob(stamp + "_*.jpg"), None)
        if path is None:
            self.skipTest("该帧已清理")
        return load_image(path)

    def test_transitions_and_zero_balance(self):
        for stamp, state in [("034741", "shop"), ("034752", "reward"), ("034801", "reward"),
                             ("035130", "shop"), ("040443", "reward"), ("040451", "shop"),
                             ("041550", "reward"), ("032726", "unknown")]:
            with self.subTest(stamp=stamp):
                self.assertEqual(reward_state(self.frame(stamp)), state)

    @unittest.skipUnless(MAA_MODELS.is_dir() and MAA_PACKAGES.is_dir(), "缺少本地 Maa OCR")
    def test_ocr_preserves_confirmation_and_distinguishes_search_results(self):
        from stronghold.live.live_vision import Vision
        from stronghold.live.maa_reader import MaaReader
        from stronghold.live.roll_runner import refine
        with MaaReader(live=False) as reader:
            vision = Vision(reader)
            for stamp, names in [("034752", ["Mon3tr", "迷迭香", "艾丽妮"]),
                                 ("035858", ["烛煌", "帕拉斯", "夕"]),
                                 ("041550", ["截云", "余", "诗怀雅"])]:
                im = self.frame(stamp)
                obs = vision.scan(im, shop_only=True)
                refine(reader, im, obs)
                refine_reward(reader, im, obs)
                self.assertEqual(obs["issues"], [])
                self.assertEqual([c["name"] for c in obs["store"][-3:]], names)
            selected = self.frame("034801")
            obs = vision.scan(selected, shop_only=True)
            refine_reward(reader, selected, obs)
            self.assertEqual(obs["store"][-3]["raw"], "确认购买")
            self.assertFalse(obs["store"][-3].get("name"))
            self.assertEqual(vision.detail_name(selected), "Mon3tr")
