"""复现 N20 炎灵巧局的招募、卖价和休整结算。"""
from tempfile import TemporaryDirectory
import unittest

from stronghold.live.hire_log import tally
from stronghold.market.economy import sale_check
from stronghold.market.roll_policy import prepare,decide
from stronghold.market.sale_value import sale_values,trade
from stronghold.strategy.end_turn import rest_growth,formation_plan
from stronghold.strategy.lineup_value import hire_trade,hire_increment
from stronghold.strategy.operator_traits import sale_refund
from stronghold.strategy.ratings import Ratings
from tests.test_n17_review import snapshot
from tests.test_market_guards import SAFE,state


class N20Hires(unittest.TestCase):
    def yan(self,names,positions,**kw):
        s=state(names,route="炎灵巧",map="m04",custom={"赤刃明霄陈":5},
                actualDifficulty=20,maxBoard=9,life=11,free=0,level=5,**kw)
        s.pop("active",None)
        for u,p in zip(s["roster"],positions):
            u.update(pos=list(divmod(p,10)) if p else None,facing="右")
        return s

    def test_r13_shop_before_last_three_rolls(self):
        s=self.yan("塞雷娅 Mon3tr 锡人 风絮* 夕 仇白* 余 华法琳* 赤刃明霄陈 夕 可露希尔 老鲤 赤刃明霄陈 烛煌",
                   [12,22,0,13,21,33,42,23,32,11,0,0,0,0],
                   round=13,coins=3,hires=5,layers={"炎":383,"灵巧":167,"聚合":179},
                   screen="shop",store=["莱塔尼亚小鼓","罗比菈塔","安哲拉","溯光星源","铃兰","-"])
        o=dict(round=13,rolls=3,floor=0,low=73,high=75,risk="临界",
               weights={"赤刃明霄陈":100,"安哲拉":0,"罗比菈塔":0})
        suggestion=decide(prepare(s,o),s)
        self.assertEqual((suggestion["op"],suggestion["name"]),("review","铃兰"))
        self.assertEqual([x["name"] for x in suggestion["salePlan"]["sell"]],["烛煌"])
        self.assertEqual(suggestion["foxLink"]["gain"],12)
        o["weights"]["铃兰"]=0
        self.assertNotIn("foxLink",prepare(s,o)["table"]["铃兰"])

    def test_r15_one_swap_preserves_both_carries_and_wind(self):
        s=self.yan("塞雷娅 风絮* 华法琳* 仇白* 赤刃明霄陈 铃兰 仇白* 余* 赤刃明霄陈 Mon3tr",
                   [12,22,32,42,52,23,33,43,53,0],boss="boss_15",round=15,
                   coins=0,hires=9,layers={"炎":586,"灵巧":253,"聚合":259})
        s["roster"][4]["equipment"]=["汲取者之喙"]
        r=formation_plan(s)
        self.assertFalse(r["before"]["suzuran"][0]["skill3Hit"])
        self.assertTrue(r["after"]["suzuran"][0]["skill3Hit"])
        self.assertEqual(r["moves"],1)
        self.assertEqual({r["steps"][0]["name"],r["steps"][0]["otherName"]},{"华法琳","铃兰"})
        self.assertEqual(r["before"]["copies"],r["after"]["copies"])
        self.assertTrue(all(u["hit"] and u["agile"] for u in r["after"]["finishers"]))

    def test_r10_to_r15_real_rest_gains(self):
        active={"炎":3,"聚合":2}
        for hires,dusks,yan,care in [(11,1,86,64),(4,2,48,32),(9,2,100,64),
                                      (5,2,60,40),(5,1,50,40),(9,0,64,64)]:
            field=[dict(name="塞雷娅",pos=[1,2],facing="右"),
                   dict(name="风絮",elite=True,pos=[2,2])]
            field.extend(dict(name="夕",pos=[3+i,3]) for i in range(dusks))
            gains=[hire_increment(field,active,i) for i in range(hires)]
            self.assertEqual([sum(g.get(b,0) for g in gains) for b in active],[yan,care])
        self.assertEqual(rest_growth(["夕","夕"],[1,1],{0,1},active,5),20)

    def test_manual_totals_plus_verified_purchases(self):
        with TemporaryDirectory() as work:
            self.assertIsNone(tally(work,13,bought="仇白")["hires"])
            self.assertEqual(tally(work,13,counts=[3,0])["hires"],3)
            self.assertEqual(tally(work,13,bought="仇白")["hires"],4)
            tally(work,13,counts=[4,1])
            row=tally(work,13,counts=[4,1])
            self.assertEqual((row["shopBuys"],row["scriptBuys"],row["hires"]),(4,2,5))
            with self.assertRaises(ValueError):
                tally(work,13,counts=[1,0])
            self.assertIsNone(tally(work,14)["hires"])

    def test_wind_does_not_spend_the_last_budget_blindly(self):
        s=dict(snapshot(),coins=3,store=["-","角峰","-","-","-","-"])
        o=dict(round=11,weights={"角峰":0,"至简":1},rolls=5,risk="宽裕",floor=0)
        p=prepare(s,o)
        self.assertEqual(p["hireProgress"]["remaining"],2)
        self.assertEqual(decide(p,s,2)["op"],"review")
        self.assertEqual(decide(dict(p,paidRolls=1),s,2)["op"],"roll")
        self.assertEqual(decide(dict(p,free=1),s,2)["cost"],0)
        self.assertEqual(decide(prepare(dict(s,hires=8),o),s,2)["op"],"roll")
        self.assertIsNone(prepare(dict(s,hires=None),o)["hireProgress"]["remaining"])
        self.assertEqual(prepare(s,dict(o,risk="高危"))["hireProgress"]["budget"],0)

    def test_trade_uses_actual_sale_price(self):
        s=dict(snapshot(),coins=1)
        s["roster"]+=[dict(name="温蒂",uid=6),dict(name="海沫",uid=7,sellPrice=4)]
        q=Ratings(s,SAFE)
        self.assertEqual(sale_refund(dict(name="海沫",sellPrice=8)),1)
        self.assertEqual(sale_refund(dict(name="海沫",elite=True,sellPrice=8)),8)
        self.assertEqual(sale_check(s,"铃兰",4,[7],q)["balance"],1)
        plan=trade(sale_values(q),dict(name="铃兰",cost=4,score=96),1,2)
        self.assertEqual(len(plan["sell"]),1)
        self.assertEqual(plan["balance"],plan["refund"]-3)
        self.assertEqual(hire_trade(Ratings(snapshot(),SAFE),"温蒂",3,3)["net"],0)
        self.assertIsNone(hire_trade(Ratings(snapshot(),SAFE),"温蒂",3,2))
