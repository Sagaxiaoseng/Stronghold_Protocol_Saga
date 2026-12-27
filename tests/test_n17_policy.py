"""N17 复盘中的买卖、锁店、自编和落格复核。全部离线。"""
import itertools
import tempfile
import unittest
from unittest.mock import Mock, patch

from stronghold.core.board import Board
from stronghold.market.economy import evaluate, sale_check
from stronghold.strategy.end_turn import formation_plan
from stronghold.strategy.lineup_value import copy_target, hire_trade, ethan_candidates
from stronghold.strategy.operator_traits import own_casts, warfarin_gain
from stronghold.live.live_plan import integrate
from stronghold.live.local_turn import Session, score, small
from stronghold.strategy.opening_roster import recommend, with_opening
from stronghold.strategy.position_guard import blast_zone, formation_key, ready_check
from stronghold.strategy.ratings import Ratings, activated, counts
from stronghold.market.roll_policy import prepare, decide
from stronghold.live.roll_runner import RollSession
from stronghold.market.sale_value import sale_values, trade
from tests.test_market_guards import SAFE, state
from tests.test_n17_review import snapshot


class Opening(unittest.TestCase):
    def test_all_combinations(self):
        bonds=("精准","灵巧","奥术","谢拉格","维多利亚","炎")
        for enabled in itertools.product((False,True),repeat=len(bonds)):
            a,b,c,d,e,f=enabled
            banned=[n for n,v in zip(bonds,enabled) if not v]
            expected={}
            if a and b and (c or d):
                expected["维什戴尔"]=6
            if e:
                expected["莫菲丝"]=5
            if f:
                expected["赤刃明霄陈"]=5
            self.assertEqual(recommend(dict(bans=banned))["custom"],expected,banned)

    def test_missing_depleted_and_confirmed(self):
        self.assertEqual(recommend({})["op"],"check")
        empty=with_opening(dict(bans=[],custom={}))
        self.assertEqual(empty["custom"],{})
        sources=recommend(dict(bans=[]))["checks"]["炎"]["sources"]
        limited=recommend(dict(bans=[],banned=[*sources,"维什戴尔"]))
        self.assertEqual(limited["custom"],{"莫菲丝":5})
        self.assertFalse(limited["checks"]["炎"]["usable"])
        self.assertGreaterEqual(limited["checks"]["炎"]["members"],2)

    def test_bp_entry_and_old_weights(self):
        obs=dict(screen="bp",bans=["维多利亚","炎","奥术"])
        with tempfile.TemporaryDirectory() as folder:
            result=Session(folder).accept(obs)
            self.assertEqual(result["custom"],{"维什戴尔":6})
            self.assertEqual(result["custom"],integrate(obs)["opening"]["custom"])
        s=state("风絮",level=6,custom={"能天使":6,"新约能天使":6},
                eliteChoices=["能天使","新约能天使","夕"])
        p=prepare(s,dict(round=11,weights={"能天使":100,"新约能天使":100}))
        for n in s["custom"]:
            self.assertEqual(p["table"][n]["score"],0)
        self.assertEqual(evaluate(s,SAFE)["next"]["name"],"夕")


class TradeAndKeep(unittest.TestCase):
    def test_bench_not_credited_before_deployment(self):
        s=state("余 仇白 风絮",hires=5,screen="shop",store=["-","至简","-","-","-","-"])
        for u,pos in zip(s["roster"],[[2,3],[3,3]]):
            u.update(pos=pos,facing="右")
        s["active"]=activated(counts(s["roster"]))
        o=dict(round=11,weights={"至简":5},rolls=2,risk="宽裕")
        p=prepare(s,o)
        self.assertNotIn("hireTrade",p["table"]["至简"])
        self.assertEqual(decide(p,s)["pendingHire"]["ifDeployed"],{"炎":2})
        self.assertIn("pendingHire",evaluate(dict(s,store=["至简"]),SAFE)["next"])
        self.assertIsNone(prepare(dict(s,hires=8),o)["pendingHire"])

    def test_r10_ethan_can_swap_into_agility(self):
        s=state("陨星 华法琳 余 风絮 拜松 隐德来希 仇白 夕 霜叶 霜叶 华法琳",
                round=10,map="m10",hires=3)
        for u,pos in zip(s["roster"],[[2,2],[1,3],[2,1],[3,3],[4,4],[4,3],[2,3],[1,2]]):
            u.update(pos=pos,facing="右")
        s["active"]=activated(counts(s["roster"]))
        now,possible=ethan_candidates(Ratings(s,SAFE))
        self.assertEqual(list(now),["炎"])
        self.assertIn("华法琳",possible["灵巧"]["triples"])
        self.assertEqual(possible["灵巧"]["into"],"霜叶")
        self.assertEqual(s["active"]["炎"],5)
        self.assertEqual(s["active"]["灵巧"],4)

    def test_attack_recovery_and_silver_ceiling(self):
        qiu=dict(name="仇白",elite=True,pos=[3,3])
        silver=dict(name="凛御银灰",pos=[3,2],facing="上")
        base=own_casts(qiu,42,{},{"灵巧":150})
        actual=own_casts(qiu,42,{"灵巧":2},{"灵巧":150})
        self.assertGreater(actual,base)
        self.assertGreater(warfarin_gain(qiu,2,actual,[silver]),14)
        self.assertEqual(warfarin_gain(qiu,2,actual,[dict(silver,facing="右")]),14)

    def test_mid_card_loses_to_free_stack(self):
        s=dict(snapshot(),store=["-","黍","霜叶","至简","伊桑","拜松"])
        order=dict(round=11,weights={"黍":70,"至简":5,"霜叶":1},rolls=2,risk="宽裕")
        p=prepare(s,order)
        d=decide(p,s)
        self.assertEqual((d["op"],d["name"]),("review","至简"))
        self.assertGreater(p["table"]["至简"]["score"],p["table"]["霜叶"]["score"])
        self.assertGreater(p["table"]["霜叶"]["score"],p["table"]["黍"]["score"])
        a,b=score(dict(s,store=s["store"][2:]),SAFE)
        self.assertEqual(small(a,b)["hireTrade"]["net"],0)
        self.assertIsNone(hire_trade(Ratings(s,dict(verdict="高危",mass={})), "至简",1,1))
        self.assertIsNone(hire_trade(Ratings(dict(s,remainingSeconds=4),SAFE),"至简",1,1))

    def test_copy_only_if_facing_and_below_individual_cap(self):
        s=snapshot()
        src=dict(name="塞雷娅",uid=6,elite=False,pos=[1,2],facing="上")
        s["roster"].append(src)
        def gain():
            return hire_trade(Ratings(s,SAFE),"至简",1,1)["gain"]
        self.assertEqual(gain(),{"炎":10,"聚合":8})
        s["hires"]=8
        self.assertEqual(gain(),{"炎":2})
        src["facing"]="右"
        self.assertEqual(gain(),{"炎":4})
        src["pos"]=None
        self.assertEqual(gain(),{"炎":2})

    def test_ethan_keeps_random_card_conditional(self):
        s=dict(snapshot(),hires=7)
        s["roster"][1]["elite"]=False
        s["roster"].append(dict(name="仇白",uid=6,elite=False))
        t=hire_trade(Ratings(s,SAFE),"伊桑",3,3)
        self.assertEqual((t["net"],t["gain"],t["ifRecruited"]),(2,{"炎":6,"聚合":4},{"炎":2}))
        self.assertIn("仇白",t["triples"])
        self.assertIsNone(hire_trade(Ratings(s,SAFE),"伊桑",3,2))

    def test_missing_count_and_reserve(self):
        s=dict(snapshot(),hires=None,coins=3,store=["-","至简","-","-","-","-"])
        o=dict(round=11,weights={"至简":1},rolls=2,risk="宽裕")
        self.assertIn("hires",decide(prepare(s,o),s)["why"])
        p=prepare(dict(s,hires=0),dict(o,reserve=3))
        self.assertNotIn("hireTrade",p["table"]["至简"])

    def test_r10_batch_never_spends_last_silver(self):
        s=dict(snapshot(),round=10,coins=0,store=["伊桑"])
        s["roster"].extend([dict(name=n,uid=i,elite=False) for i,n in
                            enumerate(["凛御银灰","云迹","卡达"],6)])
        sell=["凛御银灰","云迹","卡达"]
        s["sellPlan"]=dict(sell=sell,buy="伊桑")
        book=sale_values(Ratings(s,SAFE))
        self.assertTrue(book["rows"][5]["keep"])
        self.assertIn("凛御银灰",sale_check(s,"伊桑",3,sell)["warning"])
        self.assertIn("凛御银灰",evaluate(s,SAFE)["next"]["text"])
        p=prepare(s,dict(round=10,weights={"伊桑":94},risk="宽裕"))
        self.assertIn("凛御银灰",decide(p,s)["why"])
        s["roster"].append(dict(name="凛御银灰",uid=9,elite=False))
        self.assertIsNone(sale_check(s,"伊桑",3,[6])["warning"])
        self.assertTrue(sale_check(s,"伊桑",3,[6,9])["reject"])
        book=sale_values(Ratings(s,SAFE))
        proposal=trade(book,dict(name="伊桑",cost=3,score=100),0,4)
        self.assertLessEqual(sum(a["name"]=="凛御银灰" for a in proposal["sell"]),1)
        self.assertFalse(sale_values(Ratings(state("凛御银灰"),SAFE))["rows"][0]["keep"])

    def test_r12_final_shop(self):
        s=dict(snapshot(),round=12,coins=0,store=["-","-","-","-","-","塞雷娅"])
        order=dict(round=12,weights={"塞雷娅":5},risk="宽裕",rolls=2)
        d=decide(prepare(s,order),s,2)
        self.assertEqual((d["op"],d["slot"]),("freeze",6))
        self.assertIn("风絮",d["why"])
        self.assertEqual(evaluate(dict(s,store=["塞雷娅"]),SAFE)["next"]["op"],"freeze")
        for change in (dict(autoFreeze=False),dict(weights={"塞雷娅":0})):
            self.assertNotEqual(decide(prepare(s,dict(order,**change)),s,2)["op"],"freeze")
        self.assertIsNone(copy_target(dict(s,round=15)))
        self.assertIsNone(copy_target(dict(s,maxBoard=5,roster=[dict(u,fixed=True) for u in s["roster"]])))
        self.assertIsNone(copy_target(state("风絮",round=12)))

    @patch("stronghold.live.roll_runner.time.sleep")
    def test_r12_after_buy_then_freeze(self,_):
        with tempfile.TemporaryDirectory() as folder:
            taps=[]
            runner=RollSession(Mock(),lambda f,x,y:taps.append((x,y)),lambda:True,folder)
            s=dict(snapshot(),round=12,coins=3,remaining=3,store=["-","风絮","-","-","-","塞雷娅"])
            post=dict(s,coins=0,store=["-","-","-","-","-","塞雷娅"])
            frames=iter([s,s,post,post,post,post,post])
            runner.scan=lambda:(None,next(frames))
            runner.freeze_state=Mock(side_effect=[False,False,True,True])
            runner.price=lambda f,d,n:d["cost"]
            result=runner.run(s,dict(round=12,rolls=1,weights={"风絮":100,"塞雷娅":5},risk="宽裕"))
            self.assertEqual(result["purchases"],["风絮"])
            self.assertTrue(result["frozen"])
            self.assertEqual(taps.count((955,508)),1)


class PositionReview(unittest.TestCase):
    def test_r13_surplus_keeps_end_of_round_growth(self):
        s=state("华法琳* 余* 风絮 隐德来希 仇白* 夕 Mon3tr 魔王 新约能天使 赤刃明霄陈",
                map="m10",round=13,layers={"炎":235,"灵巧":202,"聚合":68},hires=7,life=19,
                confirmedSurplus=True,custom={"新约能天使":6,"赤刃明霄陈":5},types=["元素","致命"])
        for u,p in zip(s["roster"],[[2,3],[4,3],[1,3],[4,4],[3,3],[2,2],[2,4],[3,4]]):
            u.update(pos=p,facing="右")
        actual={n for _,n,*_ in formation_plan(s)["units"]}
        self.assertTrue({"魔王","隐德来希","风絮","夕"}<=actual)
        self.assertNotIn("新约能天使",actual)

    def test_confirmed_stop_through_live_reader(self):
        s=snapshot()
        profile=dict(s,round=14,bossCenter=[8,3],bossSize=[1,1])
        s["roster"]+= [dict(name="赤刃明霄陈",elite=False,uid=6,pos=[4,3],facing="右",primary=True)]
        obs=dict(s,round=14,board=s["roster"],bench=[],custom={"赤刃明霄陈":5},
                 store=[],bossStop=[6,3],bossBindable=True)
        result=integrate(obs,profile)
        self.assertTrue(result["state"]["roster"][-1]["primary"])
        self.assertTrue(result["decision"]["supportCheck"]["bindMeasured"])
        self.assertEqual(result["decision"]["supportCheck"]["bindMiss"][0]["point"],[6,3])
        result=integrate(dict(obs,bossBindable=False),profile)
        self.assertNotIn("bindMiss",result["decision"].get("supportCheck",{}))

    def test_r8_healer_stalls_and_left_tile(self):
        b=Board("m10")
        self.assertEqual(blast_zone({"map":"m10"},b),{(x,y) for x in (3,4,5) for y in (1,2)})
        s=state("华法琳 仇白",map="m10",round=8,postMoveVerified=True)
        for u,p in zip(s["roster"],[[2,4],[2,3]]):
            u.update(pos=p,facing="下")
        def check():
            return ready_check(s,formation_key(s,s["roster"]),{"上":1})
        self.assertIn("先挡怪",check()["issues"][0])
        s["roster"][0].update(pos=[1,3],facing="右")
        self.assertTrue(b.legal(s["roster"][0],(1,3)))
        self.assertTrue(check()["ready"])
        s["roster"][1].update(pos=[4,1])
        self.assertIn("炮击区",check()["issues"][0])
        s["roster"][0].update(pos=[1,2])
        self.assertTrue(check()["ready"])

    def test_actual_position_beats_intent(self):
        s=state("魔王* 赤刃明霄陈* 烛煌",round=15,map="m10",custom={"赤刃明霄陈":5},artilleryCenters=[])
        for u,p in zip(s["roster"],[[3,2],[4,3],[4,2]]):
            u.update(pos=p,facing="右")
        expected=formation_key(s,s["roster"])
        def check():
            return ready_check(s,expected,{})
        self.assertFalse(check()["ready"])
        s["postMoveVerified"]=True
        self.assertTrue(check()["ready"])
        s["roster"][0]["pos"]=[2,4]
        self.assertIn("魔王未覆盖赤刃明霄陈、烛煌",check()["issues"])
        s["roster"][0]["pos"]=[3,4]
        self.assertIn("魔王未覆盖烛煌",check()["issues"])
        s["roster"][0]["pos"]=[3,2]
        s["roster"][1]["facing"]="左"
        self.assertFalse(check()["ready"])
        s["roster"][1].update(facing="右",elite=False)
        self.assertFalse(check()["ready"])

    def test_replan_copy_and_no_automatic_ready(self):
        s=snapshot()
        s["roster"].append(dict(uid=6,name="塞雷娅",elite=False))
        out=formation_plan(dict(s,laneLoads={}),width=2)
        self.assertTrue(out["after"]["copies"])
        self.assertFalse(out["verification"]["ready"])
        self.assertEqual(out["expectedFormation"]["round"],11)
