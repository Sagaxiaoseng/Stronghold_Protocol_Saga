"""N20 六伊满场，回退到五本道中，测试招募机会与实战刷店复核。"""
import unittest

from stronghold.market.economy import evaluate
from stronghold.market.roll_policy import prepare
from stronghold.market.sale_value import protected_growth
from stronghold.strategy.ratings import Ratings, activated, counts
from tests.test_economy import SAFE
from tests.test_ratings import snapshot


def mid(extra="", **kw):
    opts=dict(mode="个人20",actualDifficulty=20,map="m02",protocol="小贾斯汀",
              types=["致命","折射"],bans="叙拉古 阿戈尔 卡西米尔 莱塔尼亚 萨尔贡 助力 奇迹 不屈 聚合 奥术".split(),
              route="伊比利亚",layers={"灵巧":123,"伊比利亚":182,"精准":99,"远见":64},
              level=5,coins=14,life=9,round=12,upgradeCost=10,boss="boss_11",custom={})
    opts.update(kw)
    s=snapshot("承曦格雷伊 棘刺 海沫* 旅骨* 蓝毒* 空弦 流明 深靛 华法琳* "+extra,
               [[2,4],[4,4],[5,3],[4,3],[3,4],[3,3],[2,3],[4,2]],**opts)
    s["roster"][2]["sellPrice"]=8
    return s


class IberiaMidShop(unittest.TestCase):
    def test_seek_and_pair(self):
        result=evaluate(mid(),SAFE)
        self.assertEqual(result["iberia"]["need"],{"旅骨":3,"空弦":2})
        self.assertLess(result["routes"][1]["levelDelta"],0)
        self.assertEqual(set(result["next"]["seek"]),{"旅骨","空弦","瑰盐"})
        for extra in range(3):
            s=mid("旅骨 "*extra)
            q=Ratings(s,SAFE)
            card=q.next_copy("旅骨")
            self.assertEqual(card["replace"],"深靛")
            self.assertEqual(card["breaks"],["伊比利亚"])
            self.assertTrue(card["stackFit"]["doubleIberia"])
            self.assertEqual(card["stackFit"]["gain"].get("伊比利亚"),[9,None,18][extra])
            self.assertEqual(evaluate(s,SAFE)["iberia"]["need"]["旅骨"],3-extra)
        self.assertNotIn("旅骨",evaluate(mid("旅骨*"),SAFE)["iberia"]["need"])
        self.assertTrue(Ratings(mid("空弦"),SAFE).next_copy("空弦")["elite"])

    def test_no_fake_slot_no_forced_chase(self):
        for s in (mid(route="关闭"),mid(round=14),mid(life=3),mid(avoidTiles=[[5,4],[6,3]])):
            row=Ratings(s,SAFE).next_copy("旅骨")
            self.assertFalse((row.get("stackFit") or {}).get("doubleIberia"))
        for s in (mid(round=14),mid(route="关闭"),mid(life=3)):
            self.assertFalse(Ratings(s,SAFE).next_copy("空弦")["lineup"]["routePriority"])
        q=Ratings(mid(),dict(SAFE,flags=["前排承压"]))
        self.assertIn("前排承压",q.next_copy("旅骨")["checkFit"])
        veto=prepare(mid(),dict(round=12,weights={"旅骨":0,"瑰盐":0,"空弦":0},risk="宽裕"))
        for name in ("旅骨","空弦","瑰盐"):
            self.assertEqual(veto["table"][name]["score"],0)

    def test_mech_recovery_keeps_damage_and_tank(self):
        for s in (mid(round=11),mid(boss="假想敌：鳍"),mid("瑰盐"),mid(route="关闭")):
            self.assertFalse(Ratings(s,SAFE).next_copy("瑰盐").get("mechRegen"))
        s=mid(store=["瑰盐"])
        self.assertEqual(evaluate(s,SAFE)["next"]["name"],"瑰盐")
        row=Ratings(s,SAFE).next_copy("瑰盐")
        self.assertTrue(row["mechRegen"])
        self.assertEqual((row["replace"],row["breaks"]),("深靛",[]))
        self.assertTrue({"流明","瑰盐"}<=protected_growth(Ratings(mid("瑰盐"),SAFE)).keys())
        self.assertNotIn("瑰盐",evaluate(mid(banned=["瑰盐"]),SAFE)["iberia"]["seek"])

    def test_round_12_warfarin_is_still_deployed(self):
        s=mid()
        field=s["roster"]
        field[0]["pos"],field[8]["pos"]=None,field[0]["pos"]
        s["active"]=activated(counts(field))
        q=Ratings(s,SAFE)
        self.assertEqual(q.before["聚合"],2)
        self.assertTrue(q.next_copy("瑰盐")["mechRegen"])
        self.assertEqual(q.next_copy("瑰盐")["replace"],"深靛")


if __name__=="__main__":
    unittest.main()
