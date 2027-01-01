"""N20 炎队实战复现。可见机会与已经获得的收益分别检查。"""
import unittest

from stronghold.live.pilot import shop_advice
from stronghold.market.roll_policy import decide
from stronghold.strategy.lineup_value import hire_trade
from stronghold.strategy.ratings import Ratings
from tests.test_yan_trade import batch, scene, SAFE
from tests.test_finisher_routes import CHEN


def run_shop(names, held="", gold=17, level=5, r=12, link=True, risk="临界", **opts):
    s=scene(held,names,gold,round=r,hires=0)
    s.update(level=level, route="炎灵巧", bans=["谢拉格"], map="m04")
    for u in s["roster"]:
        if u["name"]=="余":
            u.update(pos=[4,2])
        if u["name"]=="仇白":
            u.update(pos=[3,2],elite=True)
        if u["name"]=="风絮":
            u.update(pos=[2,3],elite=True)
    if link:
        s["roster"].append(dict(uid=30,name="铃兰",pos=[3,3],facing="下",elite=False))
    plan=batch(s,risk=risk,**opts)
    return decide(plan,s,preview=True),plan


class InvestmentReplay(unittest.TestCase):
    def test_early_seed_waits_for_five(self):
        a,p=run_shop("山",level=4,r=8,link=False,gold=8)
        self.assertIsNone(p["yanInvestor"])
        self.assertTrue(a.get("reviewInvestor"))
        self.assertIn("五本",a["why"])
        self.assertEqual(a["op"],"review")
        self.assertFalse(run_shop("山",level=4,r=8,link=False,gold=3)[0].get("reviewInvestor"))

    def test_judgment_after_the_die_roll_and_third_investor(self):
        for names,held,target in [("锡人","","锡人"),("吉星 山","锡人","山"),
                                 ("可露希尔 锡人","山","锡人")]:
            a,p=run_shop(names,held,gold=8 if held=="山" else 14,
                         weights={CHEN:100,"山":29,"锡人":32},floor=0)
            self.assertEqual((a["op"],a.get("name")),("review",target))
            if held=="山":
                self.assertIn("共7金",a["why"])
                self.assertIn("+12",a["why"])
        a,p=run_shop("可露希尔 锡人","山",gold=6,floor=0)
        self.assertNotIn("共7金",a.get("why",""))
        a,p=run_shop("锡人 锡人","山",gold=8,floor=0)
        self.assertNotIn("同店补",a.get("why",""))

    def test_limits_and_core_first(self):
        for opt in (dict(risk="高危"),dict(weights={CHEN:100,"锡人":0}),
                    dict(dynamicTargets=False),dict(r=14),dict(gold=4),dict(reserve=12)):
            self.assertFalse(run_shop("锡人",**opt)[0].get("reviewInvestor"))
        a,p=run_shop("锡人 "+CHEN)
        self.assertEqual(a.get("name"),CHEN)

    def test_manual_advice_does_not_assume_held(self):
        s=scene("","可露希尔 锡人",8,round=12)
        self.assertIn("原价共7金",shop_advice(s)[0])
        self.assertFalse(shop_advice(dict(s,issues=["不确定"])))
        self.assertFalse(shop_advice(dict(s,screen="battle")))
        hints=shop_advice(scene("","山 余",3,round=9))
        self.assertTrue(any("若已有余" in h and "比较山" in h for h in hints))
        self.assertTrue(any("整备区三挡" in h for h in shop_advice(scene("","余",0,round=12))))

    def test_jixing_sale_does_not_advance_hires_or_budget(self):
        s=scene("","吉星",6,round=11,hires=6)
        h=hire_trade(Ratings(s,SAFE),"吉星",3,6)
        self.assertEqual((h["net"],h["netAfterResale"]),(2,1))
        self.assertEqual(h["gain"]["炎"],h["ifRecruited"]["炎"])
        self.assertEqual((s["coins"],s["hires"]),(6,6))
        a=decide(batch(s),s,preview=True)
        self.assertEqual((a["op"],a.get("name")),("review","吉星"))
        for count in [7,8,None]:
            self.assertIsNone(hire_trade(Ratings(dict(s,hires=count),SAFE),"吉星",3,6))
