"""复核点亮投资人和三连共用预算时的决策顺序，不依赖本机战绩。"""
import unittest

from stronghold.market.economy import evaluate
from stronghold.market.roll_policy import decide, prepare, replan_purchase
from stronghold.market.yan_trade import suzuran_qiu
from tests.test_economy import SAFE
from tests.test_investor_gear import r11


def order(s,**kw):
    return dict(dict(round=s["round"],risk="宽裕",rolls=5,floor=4,
                     weights={"赤刃明霄陈":100,"凛御银灰":95,"锡人":90}),**kw)


def pair(round_no=13):
    s=dict(r11(),round=round_no,coins=12,store="- 山 - - - -".split())
    s["roster"].append(dict(uid=9,name="山",pos=None,elite=False,source="简易通讯机"))
    return s


class YanDecisions(unittest.TestCase):
    def test_trigger_needs_position_and_facing(self):
        s=r11()
        suzu=next(u for u in s["roster"] if u["name"]=="铃兰")
        self.assertEqual(suzuran_qiu(s),12)
        suzu["facing"]="上"
        self.assertEqual(suzuran_qiu(s),0)
        suzu.update(facing="右",elite=True)
        s["roster"]=[u for u in s["roster"] if u.get("pos")!=[4,1]]
        s["roster"].append(dict(name="仇白",pos=[4,1],elite=False))
        self.assertEqual(suzuran_qiu(s),18)
        suzu["pos"]=None
        self.assertEqual(suzuran_qiu(s),0)

    def test_cash_checked_again_after_each_refresh(self):
        s=pair()
        plan=prepare(s,order(s))
        take=decide(plan,s,preview=True)
        self.assertEqual((take["op"],take["name"],take["score"]),("review","山",70))
        self.assertIn("3金",take["why"])
        for coins in (6,4):
            result=decide(dict(plan,coins=coins),dict(s,coins=coins),preview=True)
            self.assertIn(result["op"],("roll","stop"))
        disabled=prepare(s,order(s,weights={"山":0}))
        self.assertNotEqual(decide(disabled,s,preview=True).get("name"),"山")

    def test_avoid_expensive_shop_double_even_with_high_weight(self):
        s=dict(r11(),round=13,store="- 山 山 - - -".split())
        p=prepare(s,order(s,weights={"山":100},lastShop=True))
        self.assertEqual(p["table"]["山"]["lineup"]["triple"]["cost"],6)
        self.assertIn(decide(p,s,preview=True)["op"],("roll","stop"))

    def test_no_automatic_investor_gear_and_no_stale_budget(self):
        s=dict(r11(),store="寻呼模块 星极 承曦格雷伊 杰克 涤火杰西卡 斥罪".split())
        p=prepare(s,order(s,weights={"寻呼模块":100,"赤刃明霄陈":100}))
        for decision in (decide(p,s,preview=True),evaluate(s,SAFE)["next"]):
            self.assertEqual(decision.get("name"),"寻呼模块")
            self.assertIn(decision["op"],("review","check"))
        short=decide(dict(p,coins=7),dict(s,coins=7),preview=True)
        self.assertNotEqual(short.get("name"),"寻呼模块")
        fixed=prepare(s,order(s,dynamicTargets=False,weights={"赤刃明霄陈":100}))
        self.assertIsNone(fixed["yanInvestor"])
        self.assertFalse((fixed["table"]["寻呼模块"]["recruit"] or {}).get("investor"))

    def test_last_investor_then_pair_and_keep_finisher_priority(self):
        for r in (13,14):
            s=pair(r)
            plan=prepare(s,order(s,high=99))
            self.assertEqual(plan["yanInvestor"]["remainingTriggers"],15-r)
            for last,want in (("-","凛御银灰"),("赤刃明霄陈","赤刃明霄陈")):
                st=dict(s,store=["寻呼模块","山","凛御银灰",last,"-","-"])
                result=decide(plan,st,preview=True)
                self.assertEqual(result.get("name"),want)
                simple=evaluate(dict(st,store=[n for n in st["store"] if n!="-"]),SAFE)
                self.assertEqual(simple["next"].get("name"),want)
            post=dict(s,coins=8)
            after,updated=replan_purchase(s,plan,plan["table"]["凛御银灰"],post)
            self.assertEqual(after["active"]["投资人"],3)
            self.assertIsNone(updated["yanInvestor"])
            self.assertEqual(after["layers"],s["layers"])
            self.assertEqual(decide(updated,after,preview=True).get("name"),"山")
