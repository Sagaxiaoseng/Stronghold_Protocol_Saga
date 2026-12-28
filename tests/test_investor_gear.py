"""N20 第11回合，炎队手持山和老鲤，任一不同名投资人都能补齐。"""
import unittest
from itertools import permutations

from stronghold.core.board import RULES
from stronghold.market.recruit_gear import (PHONE, PAGER, HR, inventory_plan, investor_recommend,
                                           recommend, recruit_available)
from stronghold.market.roll_policy import decide, prepare
from stronghold.market.yan_trade import investor_window
from stronghold.strategy.miracle import market
from stronghold.strategy.ratings import Ratings, activated, counts
from tests.test_yan_trade import scene, SAFE


def r11():
    s=scene("山 老鲤",PAGER,14)
    next(u for u in s["roster"] if u["name"]=="风絮")["pos"]=[2,3]
    s["roster"].append(dict(uid=8,name="铃兰",pos=[2,1],facing="右",elite=False))
    next(u for u in s["roster"] if u["name"]=="仇白")["elite"]=True
    s["active"]=activated(counts(s["roster"]))
    return s


def ratings(**changes):
    return Ratings(dict(r11(),**changes),SAFE)


class InvestorGear(unittest.TestCase):
    def test_r11_fixed_list_reviews_pager_before_rolling_again(self):
        s=r11()
        order=dict(round=11,low=60,high=99,floor=4,dynamicTargets=False,risk="宽裕",rolls=5,
                   weights={"赤刃明霄陈":100,"塞雷娅":99,"仇白":98,"华法琳":97,"黍":96,
                            "凛御银灰":95,"锡人":94,"可露希尔":93})
        obs=dict(s,store="寻呼模块 星极 承曦格雷伊 杰克 涤火杰西卡 斥罪".split())
        a=decide(prepare(s,order),obs,1,preview=True)
        self.assertEqual((a["op"],a["name"]),("review",PAGER))
        self.assertTrue(a["recruit"]["investor"])

    def test_r11_three_different_choices(self):
        a=recommend(ratings(),PAGER,4)
        self.assertTrue(a["investor"])
        self.assertEqual(set(a["seekAny"]),{"锡人","凛御银灰","可露希尔"})
        self.assertEqual((a["draws"],a["copies"],a["pool"],a["chance"]),(3,30,52,1.))
        self.assertFalse(a["certain"])
        self.assertNotIn("必出",a["why"])
        self.assertIn("各多12层",a["why"])
        self.assertGreaterEqual(a["score"],60)
        self.assertTrue(recruit_available(a,{"山"},8))
        self.assertFalse(recruit_available(a,set(),7))
        for n in a["seekAny"]:
            self.assertFalse(recruit_available(a,{n},14))

    def test_forbidden_purchase_still_occupies_a_choice_but_bp_removes_it(self):
        q=ratings()
        q.noRecruit={"可露希尔"}
        w=investor_window(q,market(q.s))
        a=investor_recommend(q,PAGER,4,dict(w,seek=w["seek"]+["山","锡人"]))
        self.assertEqual(set(a["seekAny"]),{"锡人","凛御银灰"})
        # 三个非目标名字恰好全出，才算没有命中。
        misses=sum(x/52*y/(52-x)*z/(52-x-y) for x,y,z in permutations([15,7,8]))
        self.assertAlmostEqual(a["chance"],1-misses,places=6)
        b=recommend(ratings(banned=["可露希尔"]),PAGER,4)
        self.assertEqual((b["pool"],b["copies"],b["chance"]),(44,22,1.))

    def test_phone_prefers_carrier_with_more_unwanted_copies(self):
        q=ratings()
        w=investor_window(q,market(q.s))
        a=investor_recommend(q,PHONE,2,w)
        self.assertEqual(a["carrier"],"山")
        self.assertAlmostEqual(a["chance"],30/37,places=6)
        b=investor_recommend(q,PHONE,0,w,owned=True,upgraded=True)
        self.assertAlmostEqual(b["chance"],1-7/37*6/36,places=6)
        self.assertIsNone(investor_recommend(q,PHONE,0,dict(w,slots=2),owned=True,upgraded=True))

    def test_hr_only_counts_affordable_names(self):
        a=recommend(ratings(),HR,3)
        self.assertEqual((a["purchase"],a["total"]),(4,7))
        self.assertAlmostEqual(a["chance"],30/52,places=6)
        self.assertGreater(a["allSlots"],a["chance"])
        b=recommend(ratings(coins=11,upgradeReserve=1),HR,3)
        self.assertEqual((b["seekAny"],b["total"]),(["锡人"],6))
        self.assertAlmostEqual(b["chance"],14/52,places=6)
        self.assertIsNone(recommend(ratings(coins=9),HR,3))

    def test_explicit_goals_inventory_tier_and_window(self):
        for changes in (dict(recruitTargets=[]),dict(benchFull=True),dict(level=3),
                        dict(coins=7),dict(round=15)):
            with self.subTest(changes=changes):
                self.assertIsNone(recommend(ratings(**changes),PAGER,4))
        q=ratings(inventory=[PAGER]*RULES["maxInventory"])
        self.assertIsNone(recommend(q,PAGER,4))
        self.assertEqual(inventory_plan(q)[0]["total"],0)
        q.investorWindow=None
        self.assertFalse(inventory_plan(q))
        q.investorWindow=dict(investor_window(q,market(q.s)),need=2)
        self.assertFalse(inventory_plan(q))


if __name__=="__main__":
    unittest.main()
