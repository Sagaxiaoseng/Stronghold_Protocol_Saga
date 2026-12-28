"""炎队整备区投资人在交易前后的保留与变现，全部离线。"""
import unittest

from stronghold.market.economy import sale_check
from stronghold.market.market_guards import INVESTORS
from stronghold.market.roll_policy import prepare, replan_purchase
from stronghold.market.sale_value import check_sell_plan, sale_values, sale_warning, trade
from stronghold.strategy.ratings import Ratings
from tests.test_yan_sales import board, SAFE


def setup(r=13,bench="山* 老鲤 黍",**kw):
    return board(r,bench=bench,field="铃兰 仇白* 华法琳 风絮 余",**kw)


class InvestorRetention(unittest.TestCase):
    def test_r13_preserve_two_distinct_investors_without_counting_them_as_active(self):
        # 已有金仇白和一对普通仇白，需变现三张才能买到第六张。
        s=setup(bench="山* 老鲤 华法琳 拜松 黍 仇白 仇白",cash=0,
                sellPlan=dict(sell=[6,8,9],buy="仇白"))
        book=sale_values(Ratings(s,SAFE))
        self.assertNotIn("投资人",book["active"])
        self.assertFalse(book["yanInvestors"])
        self.assertIn("投资人",check_sell_plan(s,book))
        self.assertIn("投资人",sale_check(s,"仇白",3,[6,8,9])["warning"])
        choice=trade(book,dict(name="仇白",cost=3,score=100,merge=True),0,7)
        self.assertEqual({a["uid"] for a in choice["sell"]},{8,9,10})
        self.assertEqual(choice["lost"],[])

    def test_redundant_copies_are_disposable_but_not_all_together(self):
        book=sale_values(Ratings(setup(bench="山* 老鲤 山"),SAFE))
        for i in (5,7):
            self.assertFalse(book["rows"][i]["keep"])
            self.assertIsNone(sale_warning(book,{i}))
        self.assertIn("投资人",sale_warning(book,{5,7}))
        self.assertIn("投资人",sale_warning(book,{6}))

    def test_only_reserve_when_next_trigger_and_third_member_are_possible(self):
        wrong=setup()
        wrong["roster"][0]["facing"]="左"
        banned=sorted(INVESTORS-{"山","老鲤"})
        for s in (wrong,setup(15),setup(life=3),setup(banned=banned),dict(setup(),route="关闭")):
            book=sale_values(Ratings(s,SAFE))
            self.assertFalse(book["rows"][5]["keep"])
            self.assertIsNone(sale_warning(book,{5}))
        risk=sale_values(Ratings(setup(),dict(SAFE,verdict="高危")))
        self.assertIsNone(sale_warning(risk,{5}))

    def test_verified_purchases_rebuild_protection_each_time(self):
        s=setup(bench="山*",cash=15,store=["-","老鲤","锡人","-","-","-"])
        plan=prepare(s,dict(round=13,risk="宽裕",weights={"老鲤":90,"锡人":90},rolls=2))
        self.assertIsNone(sale_warning(plan["saleBook"],{5}))
        for slot in (1,2):
            store=list(s["store"])
            item=plan["table"][store[slot]]
            store[slot]="-"
            s,plan=replan_purchase(s,plan,item,dict(coins=s["coins"]-item["cost"],store=store))
            book=plan["saleBook"]
            self.assertIn("投资人",sale_warning(book,{5}))
            self.assertEqual(bool(book["yanInvestors"]),slot==2)
            self.assertEqual("投资人" in book["active"],slot==2)
