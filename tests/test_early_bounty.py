"""R3 常规三金的准备度比较，只使用本地校准与当时可见的阵容。"""
from copy import deepcopy
import json
import unittest

from stronghold.combat.early_bounty import preparation
from tests.test_stack_plan import state


SAFE = dict(verdict="宽裕", mass={})
FOUR = "镜匠 摆渡人 摆渡人 陨星"
SEVEN = FOUR + " 镜匠 陨星 霜叶"


class EarlyBounty(unittest.TestCase):
    def test_cup_progress_and_strong_four(self):
        for mode in ("个人20", "联机终极"):
            with self.subTest(mode=mode):
                four = preparation(state(FOUR, mode=mode), SAFE)
                seven = preparation(state(SEVEN, mode=mode), SAFE)
                strong = preparation(state("镜匠 拉普兰德 卡达 陨星", mode=mode), SAFE)
                self.assertEqual(four["total"], 32)
                self.assertFalse(four["ready"])
                self.assertTrue(seven["ready"])
                self.assertGreater(seven["score"], four["score"])
                self.assertGreater(seven["covered"], four["covered"])
                self.assertTrue(strong["ready"])
                self.assertFalse(preparation(state("拜松 角峰 摆渡人 霜叶"), SAFE)["ready"])
                self.assertEqual(json.loads(json.dumps(seven)), seven)

    def test_only_real_three_gold_candidates(self):
        for name in ("自制投石机", "投石车", "enemy_10162_mnctpt", "enemyeffect_17_6",
                     "冒失的小弟", "未识别"):
            row = preparation(state(SEVEN, bounties=[name]), SAFE)
            self.assertEqual((row["total"], row["covered"], row["score"]), (0, 0, 0))
            self.assertFalse(row["ready"])
        # 这张持续悬赏单场 3 金，第二场不重复计入 R3。
        offers = ["投石车", "萨卡兹枯朽战车", "enemyeffect_13_6"]
        row = preparation(state(SEVEN, bounties=offers), SAFE)
        self.assertEqual((row["total"], row["covered"]), (1, 1))
        self.assertFalse(preparation(state(FOUR, bounties=offers), SAFE)["ready"])

    def test_keep_field_and_fill_open_slots_from_bench(self):
        s = state("镜匠 霜叶 卡达", maxBoard=2)
        s["roster"][0].pop("pos")
        self.assertEqual(preparation(s, SAFE, "拉普兰德"), preparation(state("霜叶 卡达"), SAFE))
        s["maxBoard"] = 3
        x = preparation(s, SAFE)
        self.assertEqual((x["field"], x["front"], x["maxBlock"]), (3, 2, 3))
        self.assertEqual(preparation(state(), SAFE)["score"], 0)
        self.assertEqual(preparation(state(), SAFE, "镜匠"), preparation(state("镜匠"), SAFE))

    def test_merge_replaces_only_two_normal_copies(self):
        s = state(FOUR + " 摆渡人*")
        before = deepcopy(s)
        after = preparation(s, SAFE, "摆渡人")
        self.assertEqual(after, preparation(state("镜匠 摆渡人* 陨星 摆渡人*"), SAFE))
        self.assertEqual(after["field"], 4)
        self.assertEqual(s, before)

    def test_lanes_air_and_contact(self):
        one = state("镜匠 卡达 卡达")
        self.assertTrue(preparation(one, SAFE)["ready"])
        two = dict(SAFE, coverage=dict(stops={"下": (4, 1)}, unguarded=["上"]))
        self.assertFalse(preparation(one, two)["ready"])
        self.assertTrue(preparation(one, two, "霜叶")["ready"])
        self.assertFalse(preparation(state(SEVEN), dict(verdict="高危"))["ready"])
        ground = state("镜匠 摆渡人 陨星", bounties=["喷气人"])
        self.assertEqual(preparation(ground, SAFE)["score"], 0)
        self.assertGreater(preparation(ground, SAFE, "卡达")["score"], 0)
        s = state("镜匠 拉普兰德 卡达", bounties=["“越长尘”"])
        before = preparation(s, SAFE)
        self.assertEqual(before["maxBlock"], 3)
        self.assertEqual(before["covered"], 0)
        s["roster"][0]["equipment"] = ["乌萨斯呼吸器"]
        self.assertGreater(preparation(s, SAFE)["score"], before["score"])


if __name__ == "__main__":
    unittest.main()
