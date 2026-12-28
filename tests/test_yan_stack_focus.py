"""炎队不为单独叠精准、奥术高价追牌。所有用例只在本地计算。"""
import unittest

from stronghold.market.roll_policy import prepare
from stronghold.strategy.ratings import Ratings
from tests.test_finisher_routes import CHEN, FIRE, FIRE_LAYERS, SAFE, state


def team(extra="",**options):
    return state((FIRE+" "+extra).strip(),**dict(
        {"route":"炎灵巧","layers":FIRE_LAYERS,"coins":18},**options))


class YanStackFocus(unittest.TestCase):
    def test_off_route_gain_and_cap_bonus_do_not_force_auto_buy(self):
        for teammate,name in [("空弦","霍尔海雅"),("霍尔海雅","薇薇安娜")]:
            with self.subTest(name=name):
                s=team(teammate)
                row=Ratings(s,SAFE).next_copy(name)
                self.assertLess(row["buyScore"],row["plainBuyScore"])
                self.assertGreater(row["lineup"]["offRouteStack"],0)
                self.assertTrue(row["layers"]["gain"] or row["layers"].get("capExtra"))
                plan=prepare(s,dict(round=11,weights={name:90},rolls=3,risk="宽裕"))
                card=plan["table"][name]
                self.assertLess(card["score"],80)
                self.assertGreaterEqual(card["score"],60)
                self.assertNotEqual(card["basis"],"本轮有效叠层")

    def test_real_pair_uses_the_facing_gain(self):
        row=Ratings(team("空弦 霍尔海雅"),SAFE).next_copy("空弦")
        self.assertEqual(set(row["stackFit"]["gain"]),{"精准"})
        self.assertIn("offRouteStack",row["lineup"])
        self.assertLessEqual(row["stackFit"]["value"],row["buyScore"])

    def test_preserve_fire_agility_and_vision(self):
        q=Ratings(team("霍尔海雅"),SAFE)
        self.assertGreater(q.next_copy("空弦")["layers"]["gain"]["灵巧"],0)
        for name in [CHEN,"仇白","夕","华法琳","空弦","隐德来希"]:
            self.assertNotIn("offRouteStack",q.next_copy(name)["lineup"])
        archer=Ratings(team("霍尔海雅 黍"),SAFE).next_copy("空弦")
        self.assertIn("远见",archer["newTiers"])
        self.assertNotIn("offRouteStack",archer["lineup"])

    def test_protect_combat_explicit_targets_and_mage_route(self):
        for s,combat in [(team("空弦",round=4),SAFE),(team("空弦",round=14),SAFE),
                         (team("空弦",route="精灵奥"),SAFE),(team("空弦",target="霍尔海雅"),SAFE),
                         (team("空弦"),dict(SAFE,verdict="高危"))]:
            row=Ratings(s,combat).next_copy("霍尔海雅")
            self.assertNotIn("offRouteStack",row["lineup"])
        air=Ratings(team(),dict(SAFE,enemyMix={"air":1})).next_copy("霍尔海雅")
        self.assertIn("补对空",air["reasons"])
        self.assertNotIn("offRouteStack",air["lineup"])
