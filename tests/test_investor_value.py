"""投资人的现金、分回合收益、定向招募和连续刷新重算。"""
import json
import unittest

from stronghold.market.economy import evaluate
from stronghold.market.roll_policy import decide
from stronghold.market.investor_value import card_value
from stronghold.market.recruit_gear import PHONE, PAGER
from tests.test_investor_gear import r11, SAFE
from tests.test_investor_search import opening
from tests.test_yan_trade import batch, scene, strategy


class InvestorValue(unittest.TestCase):
    def test_zero_one_two_held(self):
        items=[opening(*held,round=11).next_copy("锡人")["investor"]
               for held in ((),("山",),("山","老鲤"))]
        for a,b in zip(items,items[1:]):
            self.assertLess(a["chance"],b["chance"])
            self.assertLess(a["expected"],b["expected"])
            self.assertLess(a["score"],b["score"])
        self.assertEqual(items[-1]["chance"],1)

    def test_ready_trigger_and_fewer_rounds(self):
        def value(r):
            return opening("山","老鲤",round=r).next_copy("锡人")["investor"]
        earlier,later=value(9),value(14)
        self.assertGreater(earlier["expected"],later["expected"])
        for r in (9,11,13,14):
            p=batch(dict(r11(),round=r),rolls=0)
            direct=p["table"]["锡人"]["investor"]
            self.assertGreaterEqual(direct["expected"],15-r)
        s=r11()
        next(u for u in s["roster"] if u["name"]=="铃兰")["facing"]="下"
        self.assertLess(batch(s)["table"]["锡人"]["investor"]["expected"],value(11)["expected"])

    def test_first_lee_and_group_cost(self):
        early=scene("","老鲤",14,round=9)
        p=batch(early)
        card=p["table"]["老鲤"]
        self.assertEqual((card["leeIncome"]["net"],card["leeIncome"]["income"]),(3,6))
        self.assertEqual(decide(p,early,preview=True).get("name"),"老鲤")
        self.assertEqual(strategy(early)["next"].get("name"),"老鲤")
        self.assertGreater(card["dynamic"],batch(dict(early,round=13))["table"]["老鲤"]["dynamic"])
        self.assertFalse(card_value(p["yanInvestor"],"老鲤",7,4)["affordable"])
        self.assertNotIn("yanInvestor",strategy(scene("","仇白 山 老鲤 锡人",13,round=13))["next"])

    def test_spare_cash_prices_the_next_roll(self):
        w=batch(r11())["yanInvestor"]
        cheap=card_value(w,"锡人",14,3)
        tight=card_value(w,"锡人",7,3)
        self.assertGreater(tight["opportunity"],cheap["opportunity"])
        self.assertEqual(card_value(w,"锡人",6,3)["score"],0)

    def test_fresh_cash_and_roll_count_for_phone(self):
        s=dict(opening("山",round=11,coins=14).s,store=[PHONE]+["-"]*5,screen="shop")
        p=json.loads(json.dumps(batch(s,rolls=4)))
        use=decide(p,s,preview=True)
        self.assertEqual((use["op"],use["name"]),("review",PHONE))
        self.assertLess(use["recruit"]["value"]["chance"],1)
        latest=decide(p,s,4,preview=True)
        if latest.get("recruit"):
            self.assertLess(latest["recruit"]["value"]["shops"],use["recruit"]["value"]["shops"])
        short=decide(dict(p,coins=5),dict(s,coins=5),preview=True)
        self.assertNotIn("recruit",short)
        self.assertEqual(p["coins"],14)

    def test_owned_phone_before_identical_paid_gear(self):
        s=dict(r11(),store=[PHONE]+["-"]*5,inventory=[PHONE])
        roll=decide(batch(s),s,preview=True)
        normal=evaluate(dict(s,store=[PHONE]),SAFE)["next"]
        for d in (roll,normal):
            self.assertEqual(d["name"],PHONE)
            self.assertTrue(d["recruit"]["owned"])
            self.assertEqual(d["recruit"]["total"],0)
        self.assertNotIn("outcomes",normal["recruit"])

    def test_no_investment_in_high_risk(self):
        s=dict(r11(),life=2,store=[PAGER]+["-"]*5)
        p=batch(s,risk="高危")
        self.assertIsNone(p["yanInvestor"])
        self.assertNotIn("investor",p["table"]["锡人"])
        self.assertFalse((p["table"][PAGER]["recruit"] or {}).get("investor"))
