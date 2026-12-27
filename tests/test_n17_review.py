"""单人 17 级，基于本局读数的离线检查。"""
import unittest

from stronghold.core.board import Board
from stronghold.combat.boss_position import coverage_checks
from stronghold.market.economy import evaluate
from stronghold.strategy.end_turn import rest_growth
from stronghold.combat.estimate import plan
from stronghold.strategy.lineup_value import hire_trade
from stronghold.strategy.ratings import activated, counts, Ratings
from stronghold.market.roll_policy import prepare, decide, replan_purchase
from tests.test_market_guards import state, SAFE


def snapshot():
    s=state("华法琳* 仇白* 风絮* 夕 余*",life=19,hires=6,bans=[],free=0,
            map="m10",actualDifficulty=17,layers={"炎":220,"灵巧":150},
            screen="shop",store=["-","角峰","至简","-","-","-"])
    for u,xy in zip(s["roster"],[[2,3],[3,3],[1,3],[2,2],[4,4]]):
        u.update(pos=xy,facing="右")
    s["active"]=activated(counts(s["roster"]))
    return s


class Hiring(unittest.TestCase):
    def setUp(self):
        self.s=snapshot()
        self.orders=dict(round=11,weights={"角峰":8,"至简":2},rolls=3,risk="宽裕")

    def test_offer_only_for_review(self):
        p=prepare(self.s,self.orders)
        d=decide(p,self.s)
        self.assertEqual((d["op"],d["name"],d["hireTrade"]["net"]),("review","至简",0))
        self.assertEqual(d["hireTrade"]["gain"],{"炎":6,"聚合":4})
        self.assertEqual(p["table"]["角峰"]["hireTrade"]["net"],1)
        self.assertEqual(evaluate(dict(self.s,store=["至简"]),SAFE)["next"]["op"],"check")

    def test_recount_after_purchase_and_limits(self):
        s=dict(self.s,hires=7)
        p=prepare(s,self.orders)
        _,new=replan_purchase(s,p,p["table"]["角峰"],dict(coins=s["coins"]-2,store=s["store"]))
        self.assertEqual(new["table"]["至简"]["hireTrade"]["gain"],{"炎":2})
        for count in (None,12):
            p=prepare(dict(self.s,hires=count),self.orders)
            self.assertNotIn("hireTrade",p["table"]["至简"])

    def test_high_priority_zero_and_freeze(self):
        order=dict(self.orders,weights={"角峰":0,"至简":1,"华法琳":100})
        p=prepare(self.s,order)
        self.assertEqual(p["table"]["角峰"]["score"],0)
        obs=dict(self.s,store=["-","至简","华法琳","-","-","-"])
        self.assertEqual(decide(p,obs)["name"],"华法琳")
        obs["coins"]=0
        self.assertEqual(decide(prepare(obs,order),obs,3)["op"],"freeze")
        self.assertNotIn("hireTrade",prepare(self.s,dict(order,dynamicTargets=False))["table"]["至简"])

    def test_bench_and_held_pairs(self):
        self.s["roster"]+=[dict(name="霜叶",uid=6),dict(name="霜叶",uid=7)]
        q=Ratings(self.s,SAFE)
        self.assertIsNone(hire_trade(q,"霜叶",2,10))
        self.assertIsNone(hire_trade(q,"角峰",2,1))
        for u in self.s["roster"]:
            u.pop("pos",None)
        self.assertIsNone(hire_trade(Ratings(self.s,SAFE),"至简",1,2))

    def test_future_refund_does_not_fund_current_hire(self):
        q=Ratings(self.s,SAFE)
        self.assertIsNone(hire_trade(q,"波登可",3,2))
        trade=hire_trade(q,"波登可",3,3)
        self.assertEqual((trade["net"],trade["nextRefund"]),(2,1))
        self.assertIsNone(hire_trade(Ratings(dict(self.s,round=15),SAFE),"波登可",3,3))

    def test_r13_rest_layers_are_incremental(self):
        names=["魔王","隐德来希","风絮","夕","新约能天使","赤刃明霄陈"]
        def gain(ids):
            return rest_growth(names,[1]*6,ids,{"炎":4,"灵巧":3,"聚合":2},7)
        self.assertEqual(gain([0,1,2,3])-gain([4,5,2,3]),22)
        self.assertEqual(gain([4,5,2,3]),42)


class BossLayout(unittest.TestCase):
    def setUp(self):
        self.s=snapshot()
        self.s.update(round=15,hidden="假想敌：铳",custom={"赤刃明霄陈":5})
        self.units=self.s["roster"]
        for n,xy in [("魔王",[2,4]),("赤刃明霄陈",[4,3]),("烛煌",[4,2])]:
            self.units.append(dict(name=n,uid=len(self.units)+1,pos=xy,facing="右",elite=n!="烛煌"))
        self.s["active"]=activated(counts(self.units))
        self.board=Board("m10")

    def test_one_move_actual_and_planned(self):
        actual=plan(self.s,combat_only=True)[0]["supportCheck"]
        self.assertEqual(actual["bardMiss"],["赤刃明霄陈","烛煌"])
        self.assertEqual(actual["bardMove"],[3,2])
        self.units[5]["pos"]=[3,4]
        self.assertEqual(coverage_checks(self.s,self.units,self.board)["bardMiss"],["烛煌"])
        self.units[5]["pos"]=[3,2]
        self.assertFalse(coverage_checks(self.s,self.units,self.board)["bardMiss"])

    def test_respects_fixed_and_blocked_tiles(self):
        self.units[5]["fixed"]=True
        self.assertNotIn("bardMove",coverage_checks(self.s,self.units,self.board))
        self.units[5]["fixed"]=False
        self.s["avoidTiles"]=[[3,2]]
        self.assertEqual(coverage_checks(self.s,self.units,self.board)["bardMove"],[5,3])
        self.s["avoidTiles"].append([5,3])
        self.assertNotIn("bardMove",coverage_checks(self.s,self.units,self.board))

    def test_bind_stop_hitbox_and_immunity(self):
        self.s["bossStop"]=[6,3]
        self.assertIn("bindMiss",coverage_checks(self.s,self.units,self.board))
        self.assertNotIn("bindMiss",coverage_checks(self.s,self.units,self.board,([8,3],[3,5],False)))
        self.s["bossBindable"]=False
        self.assertNotIn("bindMiss",coverage_checks(self.s,self.units,self.board))
