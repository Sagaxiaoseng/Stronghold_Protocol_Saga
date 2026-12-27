"""N18 回放发现的路径、首领与叠层风险。纯离线，无需启动游戏。"""
import unittest
from copy import deepcopy

from stronghold.core.board import TILES, Board
from stronghold.core.routes import flight
from stronghold.combat.boss_survival import budget
from stronghold.market.roll_policy import prepare, decide
from stronghold.strategy.position_guard import ready_check, formation_key
from stronghold.strategy.operator_traits import estimate, REFERENCE
from stronghold.strategy.end_turn import formation_plan, wave
from stronghold.strategy.pepe import opening, opportunities
from tests.test_focus import team


def state(names,**kwargs):
    opts=dict(round=9,bans=[],life=23,level=5,actualDifficulty=18,
              map="m10",coins=8,layers={"灵巧":45,"精准":90,"远见":7})
    s=team(names,**{**opts,**kwargs})
    for u in s["roster"]:
        u.pop("pos",None)
    return s


def ground(fly=False):
    return [dict(id="enemy_1005_yokai" if fly else "enemy_1422_lrsldr",
                 count=12,first=2,spacing=4,gate="下",route=13 if fly else 0)]


class Routes(unittest.TestCase):
    def test_two_lanes_even_with_lopsided_loads(self):
        for key in TILES:
            with self.subTest(key=key):
                s=state("角峰 拉普兰德 华法琳 佩佩 空弦 伺夜 霍尔海雅 卡达",
                        map=key,round=8,laneLoads={"上":1,"下":99})
                a=formation_plan(s,width=1,passes=1)["after"]
                self.assertFalse(a["backlineFirst"])
                self.assertFalse(a["unblocked"])
                self.assertTrue(all(v[2] for v in a["contacts"].values()))
                self.assertEqual(a["sharedGuard"],key=="m05")

    def test_one_frontline_falls_back_to_joint_interception(self):
        s=state("佩佩 华法琳 空弦 霍尔海雅 伺夜",laneLoads={"上":1,"下":1},artilleryCenters=[])
        out=formation_plan(s,width=1,passes=1)
        a=out["after"]
        self.assertTrue(a["sharedGuard"])
        self.assertFalse(a["backlineFirst"])
        self.assertEqual([v[0] for v in a["contacts"].values()],[1,1])
        self.assertTrue(any("两路共用" in msg for msg in out["flags"]))

    def test_real_paths(self):
        b=Board("m10")
        self.assertEqual(b.grid[7,3],"#")
        self.assertGreater(len(b.variants["上"]),1)
        self.assertTrue(b.legal({"name":"空弦"},(1,2)))
        for key in TILES:
            b=Board(key)
            for g,var in b.variants.items():
                for v in var:
                    self.assertEqual(len(v),len(b.paths[g]))
                    self.assertTrue(all(b.grid[p] in "._!mgs" for p in v[1:-1]))
        self.assertEqual(Board("m03",opened=[[5,3]]).grid[5,3],"=")
        self.assertEqual(Board("m03",opened=[[2,2]]).grid[2,2],"^")
        path=flight("04",next(i for i in range(12) if flight("04",i,"上")),"上")
        self.assertIn((7,1),path)
        self.assertIn((3,4),path)
        self.assertEqual(path[0],(8,4))
        self.assertFalse(flight("04",0,"上"))

    def test_ranged_blocks_first(self):
        s=state("空弦 角峰 拉普兰德",postMoveVerified=True,artilleryCenters=[])
        for u,p in zip(s["roster"],[[6,4],[2,3],[6,2]]):
            u.update(pos=p,facing="右")
        check=ready_check(s,formation_key(s,s["roster"]),{"上":1,"下":1})
        self.assertFalse(check["ready"])
        self.assertIn("上路后排空弦先接敌",check["issues"])

    def test_early_round_only_bottom(self):
        for r in (1,2,3):
            self.assertEqual(set(wave(state("角峰",round=r))[0]),{"下"})


class Boss(unittest.TestCase):
    def test_core_direct_damage_summon_and_coverage(self):
        s=state("塞雷娅 Mon3tr 华法琳* 霍尔海雅* 鸿雪* 佩佩",round=15,hidden="假想敌：械",
                boss="假想敌：鳍",types=["持续","频次"],laneLoads={})
        s["roster"][0]["equipment"]=["不退者力场"]
        out=formation_plan(s,width=1)
        audit=out["after"]["survival"]
        self.assertTrue(audit["coDefense"])
        self.assertEqual(audit["summonTargets"],[1])
        self.assertEqual(audit["rows"][3]["firstGap"],380)
        self.assertEqual(audit["rows"][3]["safeGap"],475)
        self.assertEqual(audit["rows"][4]["safeGap"],234)
        self.assertEqual(audit["rows"][1]["twoFullBuffGap"],0)
        self.assertGreater(audit["rows"][1]["twoGap"],0)
        self.assertTrue(any("量变之械" in x for x in out["flags"]))

    def test_magic_burst_with_or_without_support(self):
        s=state("佩佩 华法琳*",boss="假想敌：鳍",round=14,laneLoads={})
        lead=wave(s)[2]
        self.assertEqual(budget(s["roster"][0],{},lead)["enhancedGap"],189)
        self.assertEqual(budget(s["roster"][1],{"协防干员":2},lead)["ringGap"],86)
        self.assertFalse(formation_plan(s)["after"]["survival"]["summonTargets"])


class Stack(unittest.TestCase):
    def test_self_kill_reliability(self):
        low=estimate("伺夜",False,{"精准":2},dict(REFERENCE,kills=40),[])
        high=estimate("伺夜",False,{"精准":2},dict(REFERENCE,siracusaKills=10),[])
        self.assertEqual(low["gain"],{"精准":2})
        self.assertEqual(high["gain"],{"精准":8})

    def test_archer_can_earn_even_if_warfarin_faces_viviana(self):
        s=state("华法琳 薇薇安娜 空弦 霍尔海雅 妮芙",maxBoard=4,laneLoads={},artilleryCenters=[])
        for u,p in zip(s["roster"],[[1,2],[2,2],[2,3],[3,3]]):
            u.update(pos=p,facing="右",fixed=True)
        s["roster"][-1]["benchOnly"]=True
        before=deepcopy(s)
        a=formation_plan(s)["after"]
        self.assertEqual(a["warfarin"][0][1],2)
        self.assertEqual(a["visionLayers"],3)
        self.assertEqual(a["visionGold"],2)
        self.assertEqual(a["archers"][0]["target"],4)
        self.assertEqual(s,before)
        s["round"]=15
        self.assertEqual(formation_plan(s)["after"]["visionGold"],0)

    def test_ration_air_and_activation(self):
        s=state("佩佩 空弦 华法琳 卡达 妮芙")
        for u,p in zip(s["roster"],[[2,1],[1,1],[2,2],[1,2],[1,3]]):
            u.update(pos=p,facing="右")
        actor=s["roster"][0]
        self.assertEqual(opening(actor,s["roster"],{}),27)
        self.assertEqual(opening(actor,s["roster"],{},True),18)
        actor.update(equipment=["萨尔贡浓茶★"])
        self.assertEqual(opening(actor,s["roster"],{},True),14.4)
        def shop(fly):
            scene=dict(s,groups=ground(fly))
            return prepare(scene,dict(round=9,weights={"迅捷作战粮":99}))["table"]["迅捷作战粮"]
        self.assertIn("reviewOnly",shop(False))
        self.assertEqual(shop(True)["score"],0)
        out=formation_plan(dict(s,groups=ground(True)))
        self.assertEqual(out["lanes"],{})
        self.assertEqual(out["after"]["pepe"][0]["opportunities"],0)
        actor.update(equipment=["萨尔贡浓茶","不退者力场"])
        self.assertNotIn("reviewOnly",shop(False))
        actor.update(equipment=["萨尔贡浓茶","虹彩活血饮料"])
        self.assertIn("挤掉虹彩活血饮料",shop(False)["reviewOnly"])

    def test_rations_only_prompt_in_shop(self):
        s=state("佩佩 空弦 华法琳 卡达 妮芙",groups=ground())
        for u,p in zip(s["roster"],[[2,1],[1,1],[2,2],[1,2],[1,3]]):
            u.update(pos=p,facing="右")
        obs=dict(screen="shop",store=["迅捷作战粮"]+["-"]*5,
                 **{k:s[k] for k in ("actualDifficulty","level","life","round","coins")})
        for weights in ({"华法琳":88},{"迅捷作战粮":99}):
            decision=decide(prepare(s,dict(round=9,weights=weights)),obs)
            self.assertEqual(decision["op"],"review")
            self.assertIn("27→18",decision["why"])
        plan=prepare(s,dict(round=9,weights={"迅捷作战粮":0}))
        self.assertEqual(plan["table"]["迅捷作战粮"]["score"],0)

    def test_pepe_tank_holds_in_range(self):
        s=state("佩佩 角峰 空弦 华法琳",groups=ground(),artilleryCenters=[])
        # 角峰在 (4,3) 接敌，怪停在 (5,3)，恰好在侧上方佩佩的锤击范围内。
        for u,p,d in zip(s["roster"],((5,4),(4,3),(1,2),(1,3)),("下","上","右","右")):
            u.update(pos=list(p),facing=d,fixed=True)
        info=formation_plan(s)["after"]["pepe"][0]
        self.assertEqual(info["screenedBy"],2)
        self.assertGreater(info["opportunities"],0)
        self.assertFalse(info["unsafe"])

    def test_contact_early_death_overkill_and_screen(self):
        b=Board("m10")
        poses={1:((4,2),"上"),2:((6,3),"左")}
        area={1:{(4,2),(4,3)},2:{(6,2),(6,3),(5,3)}}
        def evaluate(hurt=10,dps=0,stop=(4,3),start=27):
            return opportunities(b,{"下":1},{"下":(1,2000,hurt,0,35,12)},
                 (start,2223,328,40,55),1,poses,area,{1,2},{"下":stop},
                 {(4,2)},set(),{1:0,2:dps})
        self.assertTrue(evaluate(1700)[1])
        self.assertGreater(evaluate()[0],evaluate(dps=9000)[0])
        self.assertEqual(evaluate(stop=(6,3))[0],0)
        self.assertGreater(evaluate(1700,start=2)[0],evaluate(1700)[0])
