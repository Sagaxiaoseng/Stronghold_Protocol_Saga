"""远见收益与聚合保护的离线回归。"""
from copy import deepcopy
import unittest

from stronghold.market.economy import sale_check
from stronghold.market.market_guards import vision_guard
from stronghold.market.sale_value import sale_values, trade
from stronghold.strategy.end_turn import formation_plan
from stronghold.strategy.ratings import Ratings, activated, counts
from tests.test_market_guards import state, SAFE


def r12():
    s=state("仇白* 风絮* 帕拉斯 烛煌 塞雷娅 佩佩 赤刃明霄陈* W 空弦 华法琳 黍",
            actualDifficulty=20,round=12,level=5,coins=5,hires=7,route="炎灵巧",map="m12",
            types=["复苏","飞行"],boss="boss_7",bans=["聚合"],custom={"赤刃明霄陈":5},
            layers={"炎":153,"灵巧":167,"迅捷":24,"远见":4,"投资人":4})
    for u,pos in zip(s["roster"],[[3,1],[3,3],[2,1],[2,4],[3,4],[4,1],[3,2],[1,4]]):
        u.update(pos=pos,facing="下" if u["name"] in ("塞雷娅","风絮") else "右")
    s["active"]=activated(counts(s["roster"]))
    return s


class CareVision(unittest.TestCase):
    def test_one_coin_for_w(self):
        s=r12()
        before=deepcopy(s)
        v=vision_guard(s,["空弦"])
        self.assertEqual((v["active"],v["reject"],v["keep"]),(True,False,[]))
        self.assertEqual((v["income"]["gap"],v["income"]["perRound"],v["income"]["ifDeployed"]),(6,0,0))
        book=sale_values(Ratings(s,SAFE),{"华法琳":81,"黍":84})
        self.assertTrue(book["rows"][9]["keep"])
        self.assertTrue(sale_check(s,"W",3,["华法琳"])["reject"])
        # 5 金买第一张，第二张只差 1 金。
        plan=trade(book,dict(name="W",cost=3,score=90,merge=True),2,4)
        self.assertTrue(plan["worth"])
        self.assertEqual([row["name"] for row in plan["sell"]],["空弦"])
        self.assertEqual(plan["lost"],["远见"])
        self.assertEqual(s,before)
        s["roster"].pop(8)
        s["active"]=activated(counts(s["roster"]))
        self.assertFalse(vision_guard(s)["restore"])

    def test_on_board_and_empty_slot_only_when_payout_possible(self):
        s=r12()
        s["roster"][8]["pos"]=s["roster"][3].pop("pos")
        self.assertTrue(vision_guard(s,["黍"])["reject"])
        s["round"]=14
        self.assertFalse(vision_guard(s,["黍"])["reject"])
        s["roster"][8]["elite"]=True
        self.assertTrue(vision_guard(s,["黍"])["reject"])
        s["roster"][8].pop("pos")
        self.assertEqual(vision_guard(s)["income"]["ifDeployed"],6)
        s["roster"][8]["benchOnly"]=True
        self.assertFalse(vision_guard(s,["黍"])["reject"])
        s["store"]=["黍"]
        self.assertFalse(vision_guard(s,["黍"])["reject"])
        s["layers"]["远见"]=7
        self.assertTrue(vision_guard(s,["黍"])["reject"])

    def test_two_sources_measured_on_actual_tiles(self):
        s=r12()
        # 模拟按卖牌建议保华法琳、买两张 W 后的局面。限制额外换人，独立检查重叠回复。
        s["roster"].pop(8)
        s["roster"][7]["elite"]=True
        s["roster"][9]["benchOnly"]=True
        s["roster"][2]["benchOnly"]=True
        plan=formation_plan(s,width=1,passes=1)
        audit=plan["after"]
        self.assertEqual(audit["active"]["聚合"],2)
        self.assertEqual(audit["windCareLayers"],28)
        self.assertTrue(any(len(row["sources"])==2 for row in audit["regeneration"]))
        for row in audit["regeneration"]:
            self.assertAlmostEqual(row["hpPerSecond"]/2,row["elementPerSecond"],delta=.1)
        self.assertNotIn("聚合",s["layers"])

    def test_wind_and_warfarin_do_not_require_active_bp_label(self):
        s=r12()
        s["roster"][9]["benchOnly"]=True
        book=sale_values(Ratings(s,SAFE))
        self.assertFalse(book["rows"][9]["keep"])
        audit=formation_plan(s,width=1,passes=1)["after"]
        self.assertNotIn("聚合",audit["active"])
        self.assertFalse(audit["regeneration"])
        self.assertEqual(audit["windCareLayers"],0)
