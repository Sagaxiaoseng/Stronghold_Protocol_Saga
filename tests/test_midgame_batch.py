"""中期历史场景的最小阵容，测试不依赖个人实战目录或游戏进程。"""
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from stronghold.live.batch_resume import rebuild
from stronghold.live.roll_runner import RollSession
from stronghold.market.midgame import live_order
from stronghold.market.roll_policy import prepare,confirmed,replan_purchase
from tests.test_auto_batch import unit, state, view
from tests.test_investment_replay import run_shop
from tests.test_promotion_receipt import bison


def middle():
    names="塞雷娅 风絮 华法琳 仇白 余 异客 镜匠 拜松".split()
    loc=(11,21,22,32,42,23,53,33)
    team=[dict(unit(i,n,list(divmod(k,10)),elite=i in (2,8)),fixed=i<=5)
          for i,(n,k) in enumerate(zip(names,loc),1)]
    s=dict(state(),round=9,level=4,coins=11,life=8,map="m04",route="炎灵巧",
           actualDifficulty=20,custom={"赤刃明霄陈":5,"维什戴尔":6},roster=team,
           types=["复苏","频次"],layers={"炎":125,"灵巧":22,"聚合":95},upgradeCost=10,
           bans="乌萨斯 谢拉格 维多利亚 莱塔尼亚 卡西米尔 迅捷 灵巧 坚守 远见 不屈".split())
    o=dict(weights={"仇白":100,"卡达":32,"空弦":0,"伺夜":35,"深巡":32,"奥斯塔":32},
           high=75,low=60,floor=0,rolls=3)
    v=view(s,"谢拉格不融冰 空弦 奥斯塔 伺夜 深巡 卡达".split(),frozen=False)
    for slot,card in enumerate(v["store"],1):
        card["slot"]=slot
    return s,o,v


class Midgame(unittest.TestCase):
    def test_preflight_is_conservative(self):
        s,o,_=middle()
        compiled=live_order(s,dict(o,maxBuys=8,weights={"勒缪安":0,"羽毛笔":49,"仇白":90},
                                  cycleTargets=["至简"],maxTrades=0))
        self.assertEqual(compiled["weights"],{"蕾缪安":0,"仇白":90})
        self.assertEqual((compiled["maxBuys"],compiled["maxTrades"],compiled["cycleTargets"]),(6,0,[]))
        for n,v in (("错名",0),("错名",100)):
            with self.assertRaises(ValueError):
                live_order(s,dict(o,weights={n:v}))
        with self.assertRaises(ValueError):
            live_order(dict(s,roster=[unit(1,"拉普兰德b",[1,0])]),o)

    def test_auto_weights_veto_and_limits(self):
        s,o,v=middle()
        q=prepare(s,live_order(s,dict(high=75,low=60)))
        self.assertIn("localWeight",q["table"]["仇白"])
        self.assertEqual(confirmed(q,v,v,0)["op"],"buy")
        for opt in (dict(autoMidgame=False),dict(maxTrades=0),dict(reserve=9),
                    dict(risk="高危"),dict(dynamicTargets=False),
                    dict(weights={"仇白":100,"卡达":0})):
            p=prepare(s,live_order(s,dict(o,**opt)))
            a=confirmed(p,v,v,0)
            self.assertNotEqual((a["op"],a.get("name")),("buy","卡达"),opt)

    def test_missing_slot_does_not_refresh_first_finisher(self):
        s,_,_=middle()
        s.update(level=5,round=12,coins=17,layers={"炎":327,"灵巧":55,"聚合":223})
        for u in s["roster"]:
            u["fixed"]=True
        v=view(s,"- - 赤刃明霄陈 吉星 山 拜松".split(),frozen=False)
        for o in ({},dict(weights={"赤刃明霄陈":100}),dict(weights={"赤刃明霄陈":0})):
            p=prepare(s,live_order(s,o))
            a=confirmed(p,v,v,0)
            if o.get("weights",{}).get("赤刃明霄陈")==0:
                self.assertNotEqual(a.get("name"),"赤刃明霄陈")
            else:
                self.assertIn(a.get("op"),("buy","review"))
                self.assertEqual(a.get("name"),"赤刃明霄陈")

    def test_replay_only_counts_matching_funds_and_slots(self):
        from stronghold.live.midgame_replay import transaction
        s,o,v=middle()
        p=prepare(s,live_order(s,o))
        post=view(s,"聚合急救箱 蓝毒 仇白 罗比菈塔 伊桑 星源".split(),coins=8)
        post["store"]=[u["name"] for u in post["store"]]
        clicks=["935 610","935 675","1085 507"]
        self.assertTrue(transaction(p,v,clicks,post,1))
        self.assertFalse(transaction(p,v,clicks,post,2))
        self.assertFalse(transaction(p,v,clicks,dict(post,coins=7),1))
        self.assertFalse(transaction(p,v,clicks,dict(post,level=5),1))
        self.assertFalse(transaction(p,v,clicks[:1]+["803 675"],post,1))

    def test_buy_hold_roll_pair_and_stale_wallet(self):
        s,o,v=middle()
        plan=prepare(s,live_order(s,o))
        take=confirmed(plan,v,v,0)
        self.assertTrue(take["retainHire"])
        self.assertFalse(take.get("cycle"))
        sold=view(s,"谢拉格不融冰 空弦 奥斯塔 伺夜 深巡 -".split(),frozen=False,coins=9)
        t,p=replan_purchase(s,plan,take,sold,slot=10)
        self.assertEqual((t["hires"],t["roster"][-1]["name"]),(1,"卡达"))
        self.assertEqual(confirmed(p,sold,sold,0)["op"],"roll")
        n=view(t,"聚合急救箱 蓝毒 仇白 罗比菈塔 伊桑 星源".split(),coins=8,frozen=False)
        p["coins"]=8
        a=confirmed(p,n,n,1)
        self.assertTrue(a.get("carryPair"),a.get("why"))
        self.assertEqual(confirmed(p,n,dict(n,coins=7),1)["op"],"review")
        self.assertFalse(confirmed(dict(p,coins=6),dict(n,coins=6),dict(n,coins=6),1).get("carryPair"))

    def test_investor_hold_requires_funded_link(self):
        _,p=run_shop("吉星 山",gold=17)
        s=p["economyState"]
        s["roster"].append(dict(unit(31,"塞雷娅",[2,2]),facing="上"))
        for gold,expected in [(17,True),(8,False)]:
            t=dict(s,coins=gold,actualDifficulty=20)
            obs=view(t,["-","吉星","山","-","-","-"],frozen=False)
            order=live_order(t,dict(weights={"山":29,"赤刃明霄陈":100},floor=0))
            a=confirmed(prepare(t,order),obs,obs,0)
            self.assertEqual(bool(a.get("investorHold")),expected,a.get("why"))

    def test_retry_bench_only_on_stable_recovery(self):
        s,o,v=middle()
        o=live_order(s,dict(o,maxBuys=1))
        sold=view(s,"谢拉格不融冰 空弦 奥斯塔 伺夜 深巡 -".split(),coins=9,frozen=False)
        for fail in (False,True):
            with TemporaryDirectory() as tmp, patch("stronghold.live.roll_runner.time.sleep"), \
                    patch("stronghold.live.trade_receipt.open_slots",side_effect=lambda f,r:f):
                tap=Mock()
                run=RollSession(None,tap,lambda: True,tmp)
                run.price=lambda f,d,n:d["cost"]
                run.freeze_state=lambda f:False
                run.select_purchase=lambda x:set()
                run.scan=Mock(side_effect=[({9},v)]*2+[(set(),v),({9} if fail else set(),v),({10},sold)])
                result=run.run(s,o)
                self.assertEqual(tap.call_count,0 if fail else 2)
                if fail:
                    self.assertEqual(result["op"],"review")

    def test_unique_promotion_and_equipment_resume(self):
        s,o,cards=bison()
        o.update(autoMidgame=True)
        plan=prepare(s,o)
        v=view(s,cards,frozen=False)
        card=confirmed(plan,v,v,0)
        rew=dict(name="余",slot=4,before=sorted(set(range(1,11))-{4}))
        post=view(s,[cards[0],"-",*cards[2:]],coins=8)
        t,p=rebuild(s,plan,card,post,reward=rew)
        self.assertEqual(t["hires"],s["hires"]+2)
        self.assertEqual(sum(u["name"]=="拜松" and u["elite"] for u in t["roster"]),1)
        self.assertEqual(t["roster"][-1]["slot"],4)
        self.assertEqual(p["coins"],8)
        self.assertIsNone(rebuild(s,plan,card,post,reward=dict(rew,slot=3)))
        self.assertIsNone(rebuild(s,plan,dict(card,promotion=dict(card["promotion"],field=2)),post,reward=rew))
        gear=dict(kind="gear",name="精准狙击镜",cost=2)
        self.assertIsNone(rebuild(s,plan,gear,post))
        t,p=rebuild(dict(s,inventory=[]),plan,gear,post)
        self.assertEqual(t["inventory"],["精准狙击镜"])
        self.assertEqual(p["table"]["精准狙击镜"]["score"],0)
        self.assertEqual(t["hires"],s["hires"])

    def test_promotion_continues_to_next_dual_frame_no_extra_purchase(self):
        s,o,store=bison()
        o.update(autoMidgame=True,maxBuys=2,rolls=1)
        a=view(s,store)
        b=view(s,["-","-","余","W","森蚺"],coins=8)
        c=view(s,[store[0],"-",*store[2:]],coins=8)
        slots=set(range(1,11))
        with TemporaryDirectory() as tmp, patch("stronghold.live.roll_runner.time.sleep"), \
                patch("stronghold.live.trade_receipt.open_slots",side_effect=lambda f,r:f):
            tap=Mock()
            run=RollSession(None,tap,lambda:True,tmp,confirm_purchase=Mock())
            run.price=lambda f,d,n:d["cost"]
            run.freeze_state=lambda f:False
            run.select_purchase=lambda x:slots
            run.selected_target=lambda f,n:True
            run.reward_screen=lambda f,obs:"reward" if obs is b else "shop"
            run.scan=Mock(side_effect=[(slots,a)]*2+[(slots-{4},b)]*2+[(slots,c)]*2
                          +[(slots,dict(c,protocolSkill="lit"))]*2)
            out=run.run(s,o)
            self.assertEqual(run.scan.call_count,8)
            self.assertEqual(out["op"],"review")
            self.assertEqual(tap.call_count,4)
            self.assertEqual(out["purchases"],["拜松"])
            self.assertEqual(out["updates"][0]["reward"],"余")
