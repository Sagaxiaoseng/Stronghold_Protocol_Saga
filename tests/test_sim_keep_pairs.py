"""奇迹模拟中的奖励牌、普通对子与腾位顺序。"""
import unittest
from unittest.mock import patch

from stronghold.tools.miracle_sim import CLOUD, RULES, SCENARIOS, V, Pools, Run


class SimKeepPairs(unittest.TestCase):
    def setUp(self):
        cfg = SCENARIOS["本局BP"]
        self.sim = Run(Pools(cfg), cfg, 7)
        self.sim.own.clear()
        self.sim.r = 6
        self.sim.cash = 8

    def test_reward_completes_pair_then_can_merge(self):
        sim = self.sim
        sim.gain("真理")
        sim.gain("拜松")
        sim.gain("拜松")
        self.assertEqual(sim.score("真理"), 0)
        with patch.object(sim.pools, "draw", side_effect=[["真理"], []]) as draw:
            sim.gain("拜松")
            self.assertEqual((sim.own["真理"], sim.cash), (2, 8))
            sim.gain("真理")
            self.assertEqual((sim.own["真理"], draw.call_count), (3, 2))

    def test_only_plain_copies_make_a_pair(self):
        sim = self.sim
        sim.own["真理"] = 3
        sim.gain("真理", unused_reward=True)
        self.assertEqual((sim.own["真理"], sim.cash), (3, 9))
        sim.gain("真理")
        sim.gain("真理", unused_reward=True)
        self.assertEqual((sim.own["真理"], sim.cash), (5, 9))

    def test_discounted_pair_uses_current_price(self):
        sim = self.sim
        sim.gain("凯瑟琳")
        sim.gain("凯瑟琳", unused_reward=True)
        self.assertEqual((sim.own["凯瑟琳"], sim.cash), (1, 9))
        sim.layers[V] = 80
        sim.gain("凯瑟琳", unused_reward=True)
        self.assertEqual((sim.own["凯瑟琳"], sim.cash), (2, 9))

    @patch.dict(RULES, maxBoard=1, maxDeck=2)
    def test_sell_spare_before_pair_and_break_only_when_needed(self):
        sim = self.sim
        sim.gain("拜松")
        sim.gain("拜松")
        sim.gain("地灵")
        self.assertEqual((sim.own["拜松"], sim.cash), (2, 8))
        sim.gain(CLOUD)
        self.assertEqual((sim.own["地灵"], sim.own["拜松"], sim.cash), (0, 2, 9))
        sim.gain("可露希尔")
        self.assertEqual((sim.own["拜松"], sim.cash), (1, 10))

    def test_ethan_still_sells_once(self):
        sim = self.sim
        sim.gain(CLOUD)
        sim.gain("伊桑", unused_reward=True)
        self.assertEqual((sim.own["伊桑"], sim.cash), (0, 9))
