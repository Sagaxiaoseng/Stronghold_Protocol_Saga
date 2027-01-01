"""高危不能反复买负收益牌。上本后先确保还有现刷现买的余量。"""
import unittest

from stronghold.market.batch import batch_order
from stronghold.market.refresh_choice import before_roll
from stronghold.market.roll_policy import prepare
from tests.test_danger_lineup import armored_wave


def compare(coins,upgrade_cost,**kwargs):
    s=dict(armored_wave(),coins=coins,upgradeCost=upgrade_cost,route="炎灵巧",
           actualDifficulty=20,level=3,custom={},hires=0)
    order=batch_order(s,dict(weights={"余":98,"仇白":100,"风絮":100},floor=2,**kwargs))
    p=prepare(s,order)
    return before_roll(p,["-","承曦格雷伊","深靛","承曦格雷伊","深靛"],0,dict(op="roll",cost=1))


class MidgameRefresh(unittest.TestCase):
    def test_bad_defense_pick_does_not_override_search(self):
        d=compare(11,6)
        check=d["economyCheck"]
        self.assertEqual(check["advice"],"defend")
        self.assertLess(check["buy"]["value"],0)
        self.assertEqual(d["op"],"roll")
        self.assertGreater(check["upgrade"]["futureShops"],0)
        self.assertGreater(check["roll"]["value"],check["upgrade"]["value"])

    def test_future_shops_not_spendable(self):
        d=compare(10,6)
        self.assertNotIn("futureShops",d["economyCheck"]["upgrade"])
        self.assertEqual(d["op"],"roll")
        d=compare(11,6,reserve=6)
        self.assertIsNone(d["economyCheck"]["upgrade"])

    def test_upgrade_on_clear_advantage_is_reviewed(self):
        d=compare(11,4)
        self.assertEqual(d["op"],"review")
        self.assertEqual(d["economyCheck"]["action"],"upgrade")
        self.assertGreaterEqual(d["economyCheck"]["upgrade"]["value"],
                                d["economyCheck"]["roll"]["value"]+3)
