"""只核对炎队变现建议和交易顺序，不连接游戏。"""
from copy import deepcopy
import unittest

from stronghold.market.economy import evaluate, sale_check
from stronghold.market.roll_policy import prepare, decide
from stronghold.market.sale_value import sale_warning, sale_values, check_sell_plan, trade
from stronghold.strategy.finishers import CHEN
from stronghold.strategy.ratings import Ratings, counts, activated
from tests.test_market_guards import state, SAFE


def board(r=15,bench="锡人 山 老鲤",cash=3,field="仇白 华法琳 风絮 余",**opts):
    s=state(field+" "+bench,round=r,coins=cash,route="炎灵巧",layers={"炎":240,"灵巧":165},
            custom={CHEN:5},**opts)
    for i,u in enumerate(s["roster"][:len(field.split())]):
        u.update(pos=[i+1,4],facing="右")
    s["active"]=activated(counts(s["roster"]))
    return s


CORE=dict(name=CHEN,cost=4,score=100)


class YanSales(unittest.TestCase):
    def test_before_core_only_spare_copies_or_fourth_investor(self):
        for r in (9,14):
            s=board(r)
            book=sale_values(Ratings(s,SAFE))
            self.assertTrue(all(row["keep"] for row in book["rows"][4:]))
            self.assertTrue(sale_check(s,CHEN,4,["锡人"])["reject"])
            for extra in ("锡人*","可露希尔"):
                more=board(r,bench="锡人 山 老鲤 "+extra)
                book=sale_values(Ratings(more,SAFE))
                self.assertIsNone(sale_warning(book,{4}))
                self.assertIn("投资人",sale_warning(book,{4,7}))

    def test_last_shop_only_funds_real_one_or_two_coin_gap(self):
        s=board(store=[CHEN])
        before=deepcopy(s)
        book=sale_values(Ratings(s,SAFE))
        for need in (1,2):
            suggestion=trade(book,CORE,4-need,3)
            self.assertTrue(suggestion["worth"])
            self.assertTrue(all(not row["field"] for row in suggestion["sell"]))
            self.assertEqual((suggestion["refund"],suggestion["balance"],suggestion["lost"]),
                             (need,0,["投资人"]))
        for u in book["rows"][:4]:
            u["keep"]=True
        for cash,reserve,bench in ((1,0,3),(4,0,10),(4,1,3)):
            self.assertIsNone(trade(book,CORE,cash-reserve,bench,reserve=reserve))
        out=evaluate(s,SAFE)
        self.assertEqual(out["next"]["op"],"check")
        self.assertEqual(out["salePlan"]["sell"][0]["name"],"锡人")
        self.assertFalse(sale_check(s,CHEN,4,["锡人"])["reject"])
        self.assertEqual(s,before)

    def test_ordinary_store_review_never_executes_sale(self):
        s=board(store=["雪祀之衣",CHEN,"-","-","-","-"])
        p=prepare(s,dict(round=15,risk="宽裕",weights={CHEN:100},rolls=1))
        d=decide(p,dict(s,screen="shop",remaining=9),preview=True)
        self.assertEqual(d["op"],"review")
        self.assertEqual(d["salePlan"]["lost"],["投资人"])
        self.assertEqual(d["salePlan"]["sell"][0]["uid"],5)

    def test_no_credit_for_losing_investors_before_purchase(self):
        for name in ("仇白","诗怀雅","缪尔赛思","黍","承曦格雷伊","截云"):
            s=board(cash=2,target=name,sellPlan=dict(buy=name,sell=["锡人"]))
            book=sale_values(Ratings(s,SAFE))
            self.assertNotIn(name,book["yanFunding"])
            self.assertIn("投资人",check_sell_plan(s,book))
            self.assertTrue(sale_check(s,name,3,["锡人"])["reject"])
        for name in ("仇白","诗怀雅"):
            self.assertNotIn("salePlan",evaluate(board(target=name,cash=2,store=[name]),SAFE))

    def test_explicit_support_only_and_actual_price(self):
        name="圣聆初雪"
        s=board(store=[name])
        self.assertIn("投资人",sale_check(s,name,4,["锡人"])["warning"])
        for goal in (dict(target=name),dict(targets=[name])):
            opted=dict(s,**goal)
            out=evaluate(opted,SAFE)
            self.assertEqual(out["salePlan"]["buy"],name)
            self.assertEqual(out["next"]["op"],"check")
            plan=dict(opted,sellPlan=dict(buy=name,sell=["锡人"]))
            book=sale_values(Ratings(plan,SAFE))
            self.assertIsNone(check_sell_plan(plan,book))
            plan["store"]=[dict(name=name,price=3)]
            self.assertIn("差",check_sell_plan(plan,book))

    def test_protect_frontline_and_silver_and_vision(self):
        s=board(field="凛御银灰 仇白 华法琳 风絮 余",bench="锡人 山 可露希尔")
        book=sale_values(Ratings(s,SAFE))
        self.assertTrue(book["rows"][0]["keep"])
        self.assertIn("面向仇白",sale_warning(book,{0},buy=CHEN,shortage=1))
        # 只剩三名时不能用在场银灰凑钱，即使暂时没有对准仇白。
        s["roster"].pop()
        s["roster"][0]["facing"]="左"
        s["active"]=activated(counts(s["roster"]))
        self.assertTrue(sale_check(s,CHEN,4,[1])["reject"])
        # 即使之前已拆投资人，也不能再把正给仇白叠层的银灰卖掉。
        s["roster"].pop()
        s["roster"][0]["facing"]="右"
        s["active"]=activated(counts(s["roster"]))
        self.assertIn("面向仇白",sale_check(s,CHEN,4,[1])["warning"])
        s=board(bench="山 老鲤 锡人 空弦")
        s["roster"][6]["extraBond"]="远见"
        s["active"]=activated(counts(s["roster"]))
        self.assertTrue(sale_check(s,CHEN,4,["锡人"])["vision"]["reject"])
        suggestion=trade(sale_values(Ratings(s,SAFE)),CORE,3,4)
        self.assertNotIn("远见",suggestion["lost"])
        self.assertNotIn("锡人",[row["name"] for row in suggestion["sell"]])

    def test_route_off_is_unchanged(self):
        s=dict(board(11),route="关闭")
        book=sale_values(Ratings(s,SAFE))
        self.assertFalse(book["yanInvestors"])
        self.assertIsNone(sale_warning(book,{4}))
