"""收尾动作、招募池与全员换位。只用离线观测，无游戏输入。"""
import tempfile
import unittest
from unittest.mock import Mock,patch

from stronghold.core.board import Board, reach
from stronghold.combat.boss_position import hitbox
from stronghold.market.economy import evaluate
from stronghold.strategy.end_turn import formation_plan
from stronghold.live.local_turn import score,small
from stronghold.strategy.miracle import market
from stronghold.strategy.move_plan import shortest
from stronghold.market.offer_value import gear_score
from stronghold.strategy.ratings import Ratings
from stronghold.market.recruit_gear import PHONE,PAGER,HR,candidates,odds
from stronghold.market.roll_policy import prepare,decide
from stronghold.live.roll_runner import RollSession
from tests.test_market_guards import state,SAFE


class Recruit(unittest.TestCase):
    def test_first_bond_and_any_candidate_bond(self):
        s=state("空弦")
        pool=market(s)
        c=candidates(pool,"空弦",PHONE)
        self.assertIn("霍尔海雅",c)
        self.assertNotIn("空弦",c)
        self.assertNotIn("寒檀",c)
        ph=odds(pool,"空弦",PHONE,"霍尔海雅")
        self.assertAlmostEqual(ph["chance"],c["霍尔海雅"]/sum(c.values()),places=5)
        self.assertGreater(odds(pool,"空弦",PHONE,"霍尔海雅",upgraded=True)["chance"],ph["chance"])
        self.assertGreater(odds(pool,"空弦",PAGER,"霍尔海雅")["chance"],ph["chance"])
        other=market(dict(s,banned=list(c)))
        self.assertEqual(list(candidates(other,"空弦",PHONE)),["空弦"])
        self.assertIsNone(odds(market(dict(s,level=3)),"空弦",PHONE,"霍尔海雅"))

    def test_phone_when_kazimierz_missing(self):
        s=state("锏",bans=["卡西米尔"],target="薇薇安娜",store=[PHONE])
        p=market(s)
        self.assertEqual(list(candidates(p,"锏",PHONE)),["薇薇安娜"])
        self.assertTrue(odds(p,"锏",PHONE,"薇薇安娜")["certain"])
        self.assertIsNone(odds(market(dict(s,bans=["卡西米尔","莱塔尼亚"])),"锏",PHONE,"薇薇安娜"))
        e=evaluate(s,SAFE)
        self.assertEqual((e["next"]["name"],e["next"]["target"]),(PHONE,"锏"))
        order=dict(round=11,weights={"薇薇安娜":100},rolls=2,risk="宽裕")
        obs=dict(s,screen="shop",store=[PHONE,"灰喉","折光","车尔尼","星源","渡桥"])
        d=decide(prepare(s,order),obs)
        self.assertEqual((d["op"],d["name"],d["target"]),("buy",PHONE,"锏"))
        self.assertNotEqual(decide(prepare(s,dict(order,weights={"薇薇安娜":100,PHONE:0})),obs)["op"],"buy")
        visible=dict(obs,store=[PHONE,"薇薇安娜","折光","车尔尼","星源","渡桥"])
        self.assertEqual(decide(prepare(s,order),visible)["name"],"薇薇安娜")
        self.assertEqual(evaluate(visible,SAFE)["next"]["name"],"薇薇安娜")

    def test_paid_special_refresh_reserves_money(self):
        s=state("空弦",target="霍尔海雅",coins=5)
        v=gear_score(HR,Ratings(s,SAFE),[],3)
        self.assertEqual(v["recruit"]["total"],6)
        self.assertIn("defer",v)
        a=v["recruit"]
        self.assertGreater(a["allSlots"],a["chance"])
        self.assertEqual(gear_score(PAGER,Ratings(s,SAFE),[],4)["recruit"]["purchase"],0)


class Freeze(unittest.TestCase):
    def setUp(self):
        self.s=state("空弦",coins=1,free=0,layers={},store="雪祀之衣 圣聆初雪 星源 渡桥 角峰 车尔尼".split())
        self.order=dict(round=11,weights={"圣聆初雪":100},rolls=1,risk="宽裕")
        self.obs=dict(self.s,screen="shop",remaining=8)

    def test_last_and_blocked(self):
        p=prepare(self.s,self.order)
        self.assertEqual(decide(p,self.obs,1)["op"],"freeze")
        for changes in [dict(round=15),dict(round=14)]:
            s=dict(self.s,**changes)
            out=decide(prepare(s,dict(self.order,**changes)),dict(self.obs,**changes),1)
            self.assertEqual(out["op"]=="freeze",s["round"]==14)
        self.assertNotEqual(decide(prepare(self.s,dict(self.order,autoFreeze=False)),self.obs,1)["op"],"freeze")
        other=dict(self.s,coins=4)
        self.assertEqual(decide(prepare(other,self.order),dict(self.obs,coins=4),1)["op"],"buy")

    def test_freeze_both_if_only_the_elite_archer_is_owned(self):
        s=state("空弦*",round=9,coins=2,free=0,layers={"远见":30},
                store="一次性促销券 空弦 安洁莉娜 深巡 空弦 -".split())
        o=dict(round=9,weights={"空弦":72},rolls=4,floor=2,risk="宽裕")
        p=prepare(s,o)
        result=decide(p,dict(s,screen="shop"),1)
        self.assertEqual((result["op"],result.get("name")),("freeze","空弦"))
        self.assertNotEqual(decide(p,dict(s,screen="shop",store="一次性促销券 空弦 安洁莉娜 深巡 - -".split()),1)["op"],"freeze")

    @patch("stronghold.live.roll_runner.time.sleep")
    def test_last_refresh_and_one_click_only(self,_):
        for flags,verified,taps in [([False,False,True,True],True,2),([True,True],True,1),
                                    ([False,None],False,1),([False,False,False,False],False,2)]:
            with tempfile.TemporaryDirectory() as folder:
                log=[]
                run=RollSession(None,lambda f,x,y:log.append((x,y)),lambda:True,folder)
                a=dict(self.obs,coins=4,store="雪祀之衣 灰喉 星源 渡桥 角峰 车尔尼".split())
                b=dict(self.obs,coins=3)
                frames=iter([a,a,b,b,b,b])
                run.scan=lambda:(None,next(frames))
                run.price=lambda f,d,n:d["cost"]
                run.freeze_state=Mock(side_effect=flags)
                report=run.run(a,self.order)
                self.assertEqual(report["frozen"],verified)
                self.assertEqual(len(log),taps)
                self.assertEqual(log[0],(1096,508))
                self.assertLessEqual(log.count((955,508)),1)

    @patch("stronghold.live.roll_runner.time.sleep")
    def test_post_purchase_last_slot(self,_):
        with tempfile.TemporaryDirectory() as folder:
            log=[]
            run=RollSession(None,lambda f,x,y:log.append((x,y)),lambda:True,folder)
            a=dict(self.obs,coins=5)
            b=dict(a,coins=1,store="雪祀之衣 - 星源 渡桥 角峰 车尔尼".split())
            frames=iter([a,a,b,b,b,b,b])
            run.reader=Mock()
            run.scan=lambda:(None,next(frames))
            run.price=lambda f,d,n:d["cost"]
            run.freeze_state=Mock(side_effect=[False,False,True,True])
            report=run.run(a,dict(self.order,weights={"圣聆初雪":100,"角峰":96},maxBuys=1))
            self.assertEqual(report["lockTarget"],"角峰")
            self.assertEqual(report["purchases"],["圣聆初雪"])
            self.assertEqual(log[-1],(955,508))
            self.assertIn("formation",report)


class Placement(unittest.TestCase):
    def test_rotation_swap_cycle_and_replace(self):
        s=state("空弦 空弦* 角峰 华法琳")
        roster=s["roster"]
        for x,u in enumerate(roster[:3],1):
            u.update(pos=[x,4],facing="右")
        b=Board("m09")
        def steps(at):
            return shortest(b,roster,[dict(roster[i],pos=[x,4],facing="右") for x,i in enumerate(at,1)])
        self.assertEqual(steps([0,1,2]),[])
        self.assertEqual(len(steps([1,0,2])),1)
        self.assertEqual(len(steps([1,2,0])),2)
        self.assertEqual(len(steps([3,1,2])),1)
        self.assertEqual(steps([3,1,2])[0]["op"],"replace")

    def test_lanes_and_close(self):
        s=state("角峰 华法琳 维什戴尔 空弦 迷迭香",endTurn=True,level=6,layers={},custom={"维什戴尔":6},
                laneLoads={"上":0,"下":3},maxBoard=4)
        r=formation_plan(s,width=3)
        self.assertEqual(r["teams"],5)
        self.assertEqual(r["lanes"],{"下":1.})
        self.assertFalse(r["after"]["unblocked"])
        self.assertEqual(r["moves"],4)
        self.assertEqual(len({(x,y) for _,_,x,y,_ in r["units"]}),4)
        s,out=score(s,SAFE)
        self.assertIn("formation",small(s,out))

    def test_boss_and_bench_replacement(self):
        s=state("地灵 角峰 华法琳 圣聆初雪 迷迭香 Mon3tr",round=14,level=6,layers={},
                bossCenter=[8,3],bossSize=[3,5],laneLoads={},maxBoard=3)
        for x,u in enumerate(s["roster"][:3],1):
            u.update(pos=[x,4],facing="左")
        result=formation_plan(s)
        self.assertEqual(result["teams"],20)
        self.assertTrue(any(i>3 for i,*_ in result["units"]))
        self.assertFalse(result["after"]["miss"])
        for i,n,x,y,d in result["units"]:
            if n not in ["华法琳","Mon3tr"]:
                self.assertTrue(reach(dict(s["roster"][i-1],facing=d),(x,y))&hitbox([8,3],[3,5]))

    def test_boss_round_still_feeds_warfarin_target(self):
        s=state("华法琳* 空弦* 迷迭香 纯烬艾雅法拉 Mon3tr",round=14,level=6,layers={"远见":101},
                bossCenter=[8,3],bossSize=[3,3],laneLoads={},maxBoard=5)
        w,a,r,y,m=s["roster"]
        for u,pos in zip([w,a,r,y,m],[[5,4],[5,3],[4,3],[3,3],[4,4]]):
            u.update(pos=pos,facing="右")
        result=formation_plan(s)
        self.assertTrue(result["after"]["warfarin"])
        src,dst,add=result["after"]["warfarin"][0]
        self.assertEqual(src,w["uid"])
        self.assertIn(dst,[a["uid"],r["uid"]])
        self.assertGreaterEqual(add,14)
