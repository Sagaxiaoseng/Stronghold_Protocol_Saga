"""炎灵巧的投资人、获得时特质和整备区周转。"""
import unittest

from stronghold.live.local_turn import small
from stronghold.market.economy import evaluate
from stronghold.market.market_plan import compact
from stronghold.market.roll_policy import prepare, decide, replan_purchase
from stronghold.strategy.lineup_value import hire_trade
from stronghold.strategy.ratings import Ratings, activated, counts
from tests.test_economy import SAFE
from tests.test_finisher_routes import CHEN, FIRE, state


def scene(investors="锡人 山 老鲤",store="仇白",gold=10,level=0,**changes):
    names=store.split()
    s=state(FIRE,layers={"炎":180,"灵巧":52,"投资人":level},coins=gold,
            store=["-",*names,*(["-"]*(5-len(names)))],hires=8,screen="shop")
    s.update(changes)
    for n in investors.split():
        s["roster"].append(dict(uid=len(s["roster"])+1,name=n,pos=None,elite=False))
    s["active"]=activated(counts(s["roster"]))
    return s


def batch(s,**kwargs):
    opts=dict(round=s["round"],weights={CHEN:99},rolls=2,risk="宽裕")
    return prepare(s,{**opts,**kwargs})


def strategy(s):
    return evaluate(dict(s,store=[n for n in s["store"] if n!="-"]),SAFE)


class YanTrade(unittest.TestCase):
    def test_qiu_without_spare_hires(self):
        for inv,level,layers in [("",100,6),("锡人 山 山",0,6),("锡人 山 老鲤",99,12),("锡人 山 老鲤",100,18)]:
            s=scene(inv,level=level,hires=None)
            cycle=hire_trade(Ratings(s,SAFE),"仇白",3,3)
            self.assertEqual(cycle["net"],2)
            self.assertEqual(cycle["gain"],{})
            self.assertEqual(cycle["acquire"],{"炎":layers,"灵巧":layers})
            self.assertEqual(strategy(s)["next"]["op"],"check")
            self.assertEqual(decide(batch(s),s,preview=True)["hireTrade"],cycle)

    def test_replan_on_verified_receipt_only(self):
        s=scene(hires=7)
        plan=batch(s)
        offer=plan["table"]["仇白"]
        self.assertEqual(offer["hireTrade"]["gain"]["炎"],2)
        with self.assertRaises(ValueError):
            replan_purchase(s,plan,offer,dict(coins=9,store=[]))
        updated,_=replan_purchase(s,plan,offer,dict(coins=7,store=[]))
        self.assertEqual(s["layers"]["炎"],180)
        self.assertEqual(updated["layers"],{"炎":192,"灵巧":64,"投资人":0})
        self.assertEqual(updated["hires"],8)

    def test_swires_gold_is_not_available_before_purchase(self):
        for level,tokens in [(0,2),(100,3)]:
            s=scene(store="仇白 诗怀雅",gold=3,level=level,hires=7)
            first=decide(batch(s),s,preview=True)
            self.assertEqual((first["op"],first["name"]),("review","诗怀雅"))
            trade=first["hireTrade"]
            self.assertEqual((trade["tokenRefund"],trade["net"]),(tokens,2-tokens))
            self.assertEqual(trade["gain"]["炎"],2)
            self.assertEqual(strategy(s)["next"]["name"],"诗怀雅")
            self.assertIsNone(hire_trade(Ratings(s,SAFE),"诗怀雅",3,2))
        for s in (scene(),scene("锡人 山",hires=2),scene(hires=2,inventory=["维式重锤"]*4)):
            self.assertIsNone(hire_trade(Ratings(s,SAFE),"诗怀雅",3,3))

    def test_order_recomputed_after_each_roll(self):
        for n in ("仇白","诗怀雅"):
            s=scene("锡人 山",n+" 老鲤",7,hires=3)
            plan=batch(s)
            sale=decide(plan,s,preview=True)
            self.assertEqual(sale["name"],"老鲤")
            self.assertEqual(sale["yanInvestor"]["then"],n)
            answer=strategy(s)
            self.assertEqual(answer["next"]["name"],"老鲤")
            brief=compact(dict(economy=answer,round=11,life=s["life"],verdict="宽裕",flags=[],action=""))
            self.assertIn("点亮",small(s,brief)["why"])
            # 刷新后计划表复用，但当前只剩6金，不能用预期回款垫付。
            low=decide(dict(plan,coins=6),dict(s,coins=6),preview=True)
            self.assertNotIn("yanInvestor",low)
            self.assertNotIn("yanInvestor",strategy(dict(s,upgradeReserve=1))["next"])
            after,new=replan_purchase(s,plan,plan["table"]["老鲤"],dict(coins=3,store=["-",n,"-","-","-","-"]))
            self.assertEqual(after["active"]["投资人"],3)
            self.assertEqual(new["table"][n]["hireTrade"]["investorTimes"],2)

    def test_budget_and_priority(self):
        s=scene("","锡人",10)
        # 后期从零开始、无铃兰时，不再只因本店有余钱就拿第一张锡人。
        self.assertNotEqual(strategy(s)["next"].get("name"),"锡人")
        self.assertNotEqual(decide(batch(s),s,preview=True).get("name"),"锡人")
        s=scene("山 老鲤","锡人",10)
        self.assertEqual(strategy(s)["next"]["yanInvestor"]["name"],"锡人")
        self.assertEqual(decide(batch(s),s,preview=True)["name"],"锡人")
        self.assertNotIn("yanInvestor",decide(batch(s,reserve=6),s,preview=True))
        self.assertNotIn("yanInvestor",decide(batch(s,weights={"锡人":0}),s,preview=True))
        for kw in [dict(round=15),dict(benchFull=True),dict(remainingSeconds=3),
                   dict(route="关闭"),dict(life=2),dict(banned=["锡人","凛御银灰","可露希尔"])]:
            self.assertFalse(batch(dict(s,**kw)).get("yanInvestor"))
        main=scene("锡人 山","仇白 老鲤 "+CHEN,10,hires=2)
        self.assertEqual(strategy(main)["next"]["name"],CHEN)
        self.assertEqual(decide(batch(main),main,preview=True)["name"],CHEN)

    def test_full_shop_sequence_requires_all_upfront_costs(self):
        s=scene("","仇白 老鲤 山 锡人",13)
        for decision in (decide(batch(s),s,preview=True),strategy(s)["next"]):
            self.assertEqual(decision["yanInvestor"]["then"],"仇白")
            self.assertEqual(decision["name"],"老鲤")
        s["coins"]=12
        for decision in (decide(batch(s),s,preview=True),strategy(s)["next"]):
            self.assertEqual(decision["name"],"仇白")
            self.assertEqual(decision.get("yanInvestor"),None)

    def test_never_assume_sale_on_merge_or_when_disabled(self):
        s=scene("锡人 山 老鲤 仇白")
        self.assertIsNone(hire_trade(Ratings(s,SAFE),"仇白",3,10))
        self.assertNotIn("hireTrade",batch(s)["table"]["仇白"])
        for cfg in [dict(weights={"仇白":0}),dict(dynamicTargets=False),dict(risk="高危")]:
            self.assertNotIn("hireTrade",batch(scene(),**cfg)["table"]["仇白"])

    def test_ready_orb_zero_stacks(self):
        s=state(FIRE+" 赤刃明霄陈 凛御银灰 角峰",layers={"炎":180,"灵巧":52},
                inventory=["变形同构体","谢拉格不融冰"])
        ready=evaluate(s,SAFE)["latePlan"]["readyTransfer"]
        self.assertEqual((ready["target"],ready["bond"]),(CHEN,"谢拉格"))
        self.assertIn("25%",ready["reason"])
