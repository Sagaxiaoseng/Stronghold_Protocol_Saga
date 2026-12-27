"""按当时可见的局面复放小贾买牌，不接游戏，也不提前提供下一店。"""
import json
import unittest
from itertools import combinations_with_replacement

from stronghold.combat import bounty, early_bounty
from stronghold.combat.estimate import plan
from stronghold.core import planner
from stronghold.live.local_turn import score, small
from stronghold.market.economy import evaluate
from stronghold.market import fund_plan
from stronghold.market.market_plan import compact
from stronghold.market.roll_policy import prepare, decide, replan_purchase
from stronghold.strategy.miracle import market
from stronghold.strategy.ratings import Ratings
from tests.test_economy import SAFE
from tests.test_stack_plan import state


BANS = "炎 萨尔贡 乌萨斯 伊比利亚 莱塔尼亚 助力 远见 突袭 不屈 奥术".split()
FOUR = "镜匠 摆渡人 摆渡人 陨星"
SEVEN = FOUR+" 镜匠 陨星 霜叶"
STRONG = "镜匠 拉普兰德 卡达 陨星"
ORDER = dict(round=2,weights={n:100 for n in ("陨星","镜匠","卡达","霜叶","摆渡人")},rolls=3)


def game(names,coins,store,**kw):
    options=dict(level=1,coins=coins,round=2,upgradeCost=4,store=store.split(),life=23,bans=BANS)
    options.update(kw)
    return state(names,**options)


def action(s,combat=SAFE):
    return evaluate(s,combat)["next"]


class FundStrategy(unittest.TestCase):
    def test_weak_roll_and_locked_shop(self):
        def first(names,coins,store):
            return action(game(names,coins,store,round=1,upgradeCost=5))
        self.assertEqual(first("",5,"镜匠 摆渡人 野鬃")["name"],"镜匠")
        self.assertEqual(first("镜匠",3,"摆渡人 野鬃")["name"],"摆渡人")
        self.assertEqual(first("镜匠 摆渡人",1,"野鬃")["op"],"roll")
        self.assertEqual(first("镜匠 摆渡人",0,"陨星 灰喉 摆渡人")["op"],"freeze")

    def test_cup_shop_by_shop(self):
        for mode in ("联机终极","个人20"):
            with self.subTest(mode=mode):
                team="镜匠 摆渡人"
                cash=11
                offers=["陨星","灰喉","摆渡人"]
                for n in ("陨星","摆渡人"):
                    a=action(game(team,cash," ".join(offers),mode=mode))
                    self.assertEqual((a["op"],a["name"]),("buy",n))
                    offers.remove(n)
                    team+=" "+n
                    cash-=a["cost"]
                d=evaluate(game(team,cash," ".join(offers),mode=mode),SAFE)
                self.assertEqual((d["next"]["op"],d["next"]["cost"]),("roll",1))
                self.assertEqual(d["fundPlan"]["afterProbe"],6)
                self.assertEqual(d["fundPlan"]["upgradeBuyNew"],0)
                cash-=1
                offers=["陨星","镜匠","霜叶"]
                while offers:
                    a=action(game(team,cash," ".join(offers),mode=mode,events={"rolls":1}))
                    self.assertEqual(a["op"],"buy")
                    team+=" "+offers.pop(a["slot"]-1)
                    cash-=a["cost"]
                self.assertEqual(cash,0)
                out=evaluate(game(team,cash,"",mode=mode),SAFE)
                self.assertCountEqual(out["pairs"],["陨星","镜匠","摆渡人"])
                self.assertTrue(out["fundPlan"]["bounty"]["ready"])
                self.assertEqual(out["fundPlan"]["wallet"],0)

    def test_diverge_on_strength_offer_and_cash(self):
        early=game(STRONG,8,"野鬃 灰喉")
        self.assertEqual(action(early)["op"],"upgrade")
        self.assertIn("云迹",action(early)["seek"])
        self.assertEqual(action(game(FOUR,7,"灰喉"))["op"],"roll")
        self.assertEqual(action(game(FOUR,6,"灰喉",events={"rolls":1}))["op"],"upgrade")
        self.assertEqual(action(game("卡达",5,"角峰"))["name"],"角峰")
        self.assertEqual(action(game("镜匠 卡达",5,"霜叶"))["name"],"霜叶")
        self.assertEqual(action(game("镜匠",3,"陨星",upgradeReserve=2))["op"],"freeze")
        self.assertEqual(action(game("镜匠",3,"陨星",upgradeReserve=2,frozen=True))["op"],"hold")
        for invalid in (dict(store=[None]),dict(store=None),dict(store=[{"kind":"operator"}])):
            self.assertEqual(action(dict(early,**invalid))["op"],"check")
        self.assertEqual(action(dict(early,benchFull=True))["op"],"makeSpace")
        self.assertEqual(action(dict(early,setupPending=True))["op"],"hold")
        self.assertNotEqual(action(dict(early,upgradeCost=None))["op"],"upgrade")
        self.assertNotIn("fundPlan",evaluate(dict(early,protocol="夕"),SAFE))

    def test_last_two_copies_in_same_shop(self):
        s=game(STRONG,5,"镜匠 镜匠 灰喉")
        self.assertEqual(action(s)["name"],"镜匠")
        self.assertEqual(action(dict(s,store=["镜匠","灰喉"]))["op"],"upgrade")

    def test_all_three_slot_shops_under_cup_bans(self):
        # 每种店面按多重组合各验一次，只校验动作与预算，不用出现次数推算胜率。
        for team in ("镜匠 摆渡人", FOUR, STRONG, SEVEN):
            s=game(team,7,"",mode="联机终极")
            pool=market(s)
            ctx=fund_plan.prepare(s,SAFE,pool,Ratings(s,SAFE))
            cards=[c for c in pool.cards.values() if c.tier==1 and c.remaining]
            for picks in combinations_with_replacement(cards,3):
                stock=[dict(name=c.name,slot=i,cost=c.price) for i,c in enumerate(picks,1)]
                for cash in range(12):
                    a,_=fund_plan.choose(ctx,stock,cash,0)
                    self.assertLessEqual(a.get("cost",0),cash)
                    if a["op"] in ("buy","freeze"):
                        item=stock[a["slot"]-1]
                        self.assertEqual(item["name"],a["name"])
                        if a["op"]=="buy":
                            self.assertEqual(a["cost"],item["cost"])
                    if a["op"]=="upgrade" and "先升再碰" in a["text"]:
                        self.assertGreaterEqual(cash-a["cost"],pool.cards[a["seek"][0]].price)

    def test_upgrade_before_merging_and_keep_purchase(self):
        for r,lv,wallet,price in [(2,1,6,4),(3,1,6,3),(4,2,10,7)]:
            with self.subTest(r=r):
                s=game(FOUR,wallet,"摆渡人 卡达",round=r,level=lv,upgradeCost=price)
                a=action(s)
                self.assertEqual((a["op"],a["level"],a["seek"]),("upgrade",lv+1,["摆渡人"]))
                a=action(dict(s,coins=wallet-price,level=lv+1,upgradeCost=11))
                self.assertEqual((a["op"],a["name"]),("buy","摆渡人"))
                self.assertNotEqual(action(dict(s,coins=price+1))["op"],"upgrade")
        two=game("镜匠 镜匠 卡达",7,"镜匠")
        split=dict(SAFE,coverage={"stops":{"上":[2,4],"下":[2,1]},"unguarded":[]})
        self.assertEqual(action(two,split)["op"],"freeze")

    def test_same_decision_for_miracle_and_live_summary(self):
        s=game(FOUR,7,"灰喉",brief=True)
        for strategy in ("自动","通用","奇迹"):
            x=compact(plan(dict(s,strategy=strategy))[0])
            self.assertEqual(x["next"]["op"],"roll")
            self.assertIn("fundPlan",x)
            self.assertEqual(small(s,x)["r3Bounty"]["front"],3)
        self.assertEqual(action(dict(s,commandReady=True))["op"],"command")
        self.assertEqual(action(dict(s,eliteChoices=["耶拉","极光"],commandReady=True))["op"],"reward")
        _,partial=score(s,SAFE)
        self.assertIn("试刷",small(s,partial)["why"])

    def test_roll_reconsiders_latest_store(self):
        s=game(FOUR,7,"盟约之币 - 灰喉 -")
        batch=prepare(s,ORDER)
        json.dumps(batch)
        obs=dict(s,screen="shop")
        self.assertEqual(decide(batch,obs)["op"],"roll")
        batch["coins"]=6
        post=dict(obs,coins=6,store=["盟约之币","陨星","镜匠","霜叶"])
        move=decide(batch,post,rolls=1)
        self.assertEqual(move["op"],"buy")
        after=dict(post,coins=4,store=post["store"].copy())
        after["store"][move["slot"]-1]="-"
        _,reranked=replan_purchase(s,batch,move,after)
        self.assertEqual(reranked["fundContext"]["bounty"]["field"],5)
        self.assertEqual(decide(reranked,after,rolls=1)["op"],"buy")
        retry=decide(batch,dict(post,store=["盟约之币","摆渡人","卡达","灰喉"]),rolls=1)
        self.assertEqual(retry["op"],"review")
        self.assertIn("先升再碰",retry["why"])

    def test_live_reserve_and_when_to_stop(self):
        s=game("镜匠",3,"盟约之币 陨星 灰喉 角峰",upgradeReserve=2)
        obs=dict(s,screen="shop")
        a=decide(prepare(s,ORDER),obs)
        self.assertEqual((a["op"],a["name"]),("freeze","陨星"))
        self.assertNotEqual(decide(prepare(s,dict(ORDER,autoFreeze=False)),obs)["op"],"freeze")
        s=game(FOUR,2,"盟约之币 摆渡人 卡达 灰喉 角峰",level=2,upgradeCost=8)
        a=decide(prepare(s,ORDER),dict(s,screen="shop"))
        self.assertEqual((a["op"],a["name"]),("buy","摆渡人"))
        s=game(FOUR,5,"盟约之币 - 灰喉 -")
        self.assertEqual(decide(prepare(s,ORDER),dict(s,screen="shop"),rolls=3)["op"],"stop")

    def test_bounty_is_checked_again_on_round_three(self):
        s=game(SEVEN,6,"摆渡人",round=3,upgradeCost=3,bounties=["投石车","萨卡兹枯朽战车"])
        s["roster"][-1]["pos"]=[1,3]
        hits=early_bounty.covered_offers(s,SAFE)
        self.assertEqual(hits,{bounty.resolve("萨卡兹枯朽战车")})
        rows=bounty.rank(planner.Planner("个人20"),s["bounties"],3,covered=hits)["choices"]
        self.assertEqual([x["advice"] for x in rows],["核对克制","避选"])
        self.assertFalse(early_bounty.covered_offers(dict(s,life=3),SAFE))
        self.assertFalse(early_bounty.covered_offers(s,dict(SAFE,verdict="高危")))
        for u in s["roster"][4:]:
            u["pos"]=None
        self.assertFalse(early_bounty.covered_offers(s,SAFE))
