"""低费留牌只占真实现金和槽位，招募、出售与精锐奖励分开结算。"""
import unittest

from stronghold.market.batch import batch_order
from stronghold.market.economy import evaluate, sale_check
from stronghold.market.roll_policy import confirmed, prepare, replan_purchase
from stronghold.market.sale_value import sale_values, sale_warning, check_sell_plan, trade, group_loss
from stronghold.strategy.ratings import Ratings, activated, counts
from tests.test_auto_batch import yan, unit, view
from tests.test_economy import SAFE


def scene(*names, **changes):
    s=dict(yan(),bans=[],coins=10)
    for slot,name in zip((1,2,3,4,6),names):
        s["roster"].append(unit(30+slot,name.rstrip("*"),slot=slot,elite=name.endswith("*")))
    s["active"]=activated(counts(s["roster"]))
    return dict(s,**changes)


def pick(s,name,**kwargs):
    order=dict(weights={"风絮":95})
    order.update(kwargs)
    plan=prepare(s,batch_order(s,order))
    return read(plan,s,name),plan


def read(plan,s,name):
    obs=view(s,["阿戈尔重刃","-",name,"-","-","-"])
    return confirmed(plan,obs,obs,0)


class LowCostPairs(unittest.TestCase):
    def test_bison_with_full_frontline_keeps_acquisition_and_no_phantom_refund(self):
        s=scene("拜松",store=["拜松"])
        rating=Ratings(s,SAFE).next_copy("拜松")
        self.assertNotIn("defer",rating)
        self.assertGreater(rating["buyScore"],20)
        action,p=pick(s,"拜松")
        self.assertTrue(action["retainHire"])
        h=action["hireTrade"]
        self.assertEqual((h["net"],h["spend"],h["acquire"]["炎"]),(1,2,2))
        self.assertNotIn("卖",action["why"])
        self.assertIn("留对子",evaluate(s,SAFE)["next"]["text"])
        with self.assertRaises(ValueError):
            replan_purchase(s,p,dict(action,cycle=True),dict(coins=9,store=[]),cycled=True)
        s2,p2=replan_purchase(s,p,action,dict(coins=8,store=[]),slot=2)
        self.assertEqual((s2["hires"],s2["layers"]["炎"],s2["layers"]["坚守"]),(1,40,2))
        self.assertEqual((p2["trades"],p2["retainedHires"],p2["bench"]),(0,1,7))
        self.assertEqual(s2["active"],s["active"])

    def test_acquire_after_gold_is_a_new_hire_not_a_pair_or_sale(self):
        s=scene("拜松*")
        action,p=pick(s,"拜松")
        self.assertEqual((action["op"],action.get("retainHire")),("buy",True))
        self.assertFalse(action.get("cycle") or action["hireTrade"]["pair"])
        self.assertNotIn("拜松",p["pairCandidates"])
        after,p2=replan_purchase(s,p,action,dict(coins=8,store=[]),slot=2)
        self.assertEqual((after["hires"],after["layers"]["炎"]),(1,40))
        self.assertNotIn("拜松",p2["stackCandidates"])
        for opts in (dict(maxTrades=0),dict(weights={"拜松":0}),dict(reserve=7),
                     dict(lockTargets=["拜松"]),dict(dynamicTargets=False)):
            d,_=pick(s,"拜松",**opts)
            self.assertFalse(d.get("retainHire") or d.get("cycle"),opts)

    def test_cash_and_space_rechecked_even_after_refresh(self):
        s=scene(coins=6)
        d,p=pick(s,"至简",reserve=2)
        self.assertTrue(d["retainHire"])
        tight=read(dict(p,coins=5),dict(s,coins=5),"至简")
        self.assertTrue(tight["cycle"])
        self.assertEqual(tight["hireTrade"]["spend"],0)
        self.assertNotIn("留整备区",tight["why"])
        d,p=pick(scene("霜叶","摆渡人","野鬃","拜松"),"至简")
        self.assertEqual(p["bench"],9)
        self.assertTrue(d["cycle"])
        self.assertIn("最后一个整备位",d["why"])

    def test_pair_does_not_override_limits_or_authorize_a_sale(self):
        s=scene("至简")
        self.assertTrue(pick(s,"至简")[0]["retainHire"])
        for opts in (dict(maxTrades=0),dict(weights={"至简":0}),dict(dynamicTargets=False),
                     dict(risk="高危"),dict(reserve=9),dict(lockTargets=["至简"])):
            d,_=pick(s,"至简",**opts)
            self.assertFalse(d.get("retainHire") or d.get("cycle"),opts)
        d,_=pick(scene("至简",hires=8),"至简")
        self.assertNotEqual(d["op"],"buy")
        first,p=pick(scene(),"至简",maxTrades=1)
        s,p=replan_purchase(scene(),p,first,dict(coins=9,store=[]),slot=1)
        self.assertNotEqual(read(p,s,"至简")["op"],"buy")

    def test_real_pair_only_and_third_copy_on_a_fresh_order(self):
        for n in ("至简","拜松","摆渡人"):
            s=scene(n,n)
            d,p=pick(s,n)
            self.assertEqual((d["op"],d.get("name"),d.get("merge")),("review",n,True))
            self.assertFalse(d.get("cycle"))
            self.assertFalse(p["pairCandidates"])
            self.assertNotEqual(pick(s,n,weights={n:0})[0].get("name"),n)
        s=scene("拜松*","拜松")
        book=sale_values(Ratings(s,SAFE))
        self.assertFalse(any(a["lowPairBonus"] for a in book["rows"]))
        self.assertNotIn("拜松",pick(s,"拜松")[1]["pairCandidates"])

    def test_sales_prefer_a_spare_but_can_fund_an_actual_shortfall(self):
        s=scene("拜松","拜松","霜叶")
        book=sale_values(Ratings(s,SAFE))
        first=len(s["roster"])-3
        self.assertIn("对子",sale_warning(book,{first}))
        self.assertIn("对子",sale_warning(book,{first,first+2},shortage=1))
        self.assertIn("对子",sale_check(s,"镜匠",2,[31])["warning"])
        self.assertIn("对子",check_sell_plan(dict(s,sellPlan=dict(buy="镜匠",sell=[31])),book))
        self.assertIsNone(sale_warning(book,{first},shortage=1))
        self.assertIsNone(sale_warning(book,{first},make_space=True))
        pair=book["rows"][-3:-1]
        self.assertAlmostEqual(group_loss(book,pair)[0],sum(a["use"] for a in pair)-pair[0]["lowPairBonus"])
        item=dict(name="镜匠",cost=2,score=100)
        self.assertIsNone(trade(book,item,10,8))
        for row in book["rows"][:-3]:
            row["keep"]=True
        for cash,slots in ((1,8),(10,10)):
            best=trade(book,item,cash,slots)
            self.assertEqual([a["uid"] for a in best["sell"]],[33])
        book["rows"][-1]["keep"]=True
        self.assertEqual(len(trade(book,item,1,8)["sell"]),1)
