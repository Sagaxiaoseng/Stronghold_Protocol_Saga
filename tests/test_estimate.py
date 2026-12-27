"""python -B -X utf8 -m unittest -v，离线检查输入隔离、站位、预算和旧脚本适配。"""
from stronghold.paths import EXAMPLES
import json
from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch
from subprocess import TimeoutExpired

from stronghold.core.board import TILES, Board, GATES, BLUE, formation, blocker, planner
from stronghold.demo import SAMPLE, state, decide
from stronghold.combat.estimate import SAFE, RISK, MID, plan, income, shopping


class Checks(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.q = json.loads(SAMPLE.read_bytes())

    def test_prediction_blind(self):
        for r in range(2,16):
            past = dict(self.q,rounds=self.q["rounds"][:r-1])
            s = state(past,r,True)
            self.assertEqual(s,state(self.q,r,True))
            self.assertTrue(all(t<r for t in s["seen"]))
            self.assertNotIn("groups",s)
            out,_ = plan(s)
            self.assertAlmostEqual(sum(out["mass"].values()),1,places=4)
            self.assertLess(len(json.dumps(out,ensure_ascii=False)),2000)

    def test_frozen_input(self):
        q = deepcopy(self.q)
        for r,z in enumerate(q["rounds"],1):
            z["battle"] = {"groups":z["battle"]["groups"]}
            prior = self.q["rounds"][r-2:r-1] if r>1 else []
            frozen = dict(q,rounds=prior+[z])
            frozen["rounds"] = [None]*(r-1-len(prior))+frozen["rounds"]
            for key in ("layers","hpOut","effective","qualify"):
                z.pop(key,None)
            self.assertEqual(state(frozen,r),state(self.q,r))

    def test_known_deductions(self):
        q=self.q
        s=state(q,4,True)
        self.assertEqual(plan(s)[0]["cases"],12)
        s["seen"][4]="致命"
        self.assertEqual(plan(s)[0]["cases"],3)
        s["seen"][4]="雪怪小队"
        self.assertEqual(plan(s)[0]["cases"],1)
        custom=json.loads((EXAMPLES/"示例输入.json").read_bytes())
        self.assertEqual(plan(custom),plan(dict(state(q,4,True),target="折光")))

    def test_growth(self):
        self.assertEqual(income(state(self.q,6),39,True),
                         dict(end=[39,43],gain=[15,19],need=[0,4],gap=312))
        self.assertEqual(income(dict(round=13),0,True)["end"][0],351)
        self.assertEqual(income(dict(round=14),350,True)["need"][0],1)
        self.assertIsNone(income(dict(round=15),10,True))
        self.assertIsNone(income(dict(round=4),0,False))
        self.assertEqual(plan(state(self.q,4,True))[0]["effective"],0)

    def test_board(self):
        for key in TILES:
            b=Board(key)
            self.assertEqual(len(b.grid),28)
            for g,path in b.paths.items():
                self.assertEqual(path[0],GATES[g])
                self.assertEqual(path[-1],BLUE)
                self.assertTrue(all(b.grid[p] in "._!mgs" for p in path[1:-1]))
                for a,c in zip(path,path[1:]):
                    self.assertEqual(abs(a[0]-c[0])+abs(a[1]-c[1]),1)
            for z in self.q["rounds"]:
                team = [dict(u,pos=None) for u in z["roster"] if u["pos"]]
                moves = formation(b,team,{"上":1,"下":1})
                self.assertEqual(len(moves),len({tuple(u["pos"])for u in moves}))
                self.assertTrue(all(b.legal(u,tuple(u["pos"])) for u in moves))
                if sum(blocker(u) for u in moves)>=2:
                    for lane in b.lanes.values():
                        self.assertTrue(any(tuple(u["pos"]) in lane and blocker(u) for u in moves))
        b=Board("m04")
        self.assertEqual({g:list(map(list,path)) for g,path in b.paths.items()},self.q["paths"])
        self.assertEqual({p for p in b.grid if b.legal({"name":"霜叶"},p)},
                         {(v["x"],v["y"]) for row in self.q["grid"] for v in row if v["deploy"]})
        placed=formation(b,[dict(name="霜叶",uid=9)],{"上":10,"下":1})
        self.assertIn(tuple(placed[0]["pos"]),b.lanes["上"] & b.lanes["下"])

    def test_repair(self):
        out,_=plan(state(self.q,4))
        self.assertEqual(out["alternative"]["moves"],{"霜叶#2":[6,3]})
        self.assertEqual(out["positions"]["霜叶#2"],[6,2])
        self.assertEqual(out["alternative"]["verdict"],SAFE)

    def test_budget_buy(self):
        s=dict(state(self.q,4,True),target="折光",upgradeReserve=2)
        orig=shopping(s,MID)
        s["roster"]=s["roster"]+[dict(name="折光",uid=9,copies=3,elite=True,pos=None),
                                  dict(name="折光",uid=10,copies=1,pos=[4,2])]
        buy=shopping(s,MID)
        self.assertEqual(buy["poolLeft"],orig["poolLeft"]-4)
        self.assertLess(buy["buy"],orig["buy"])
        self.assertEqual(shopping(s,SAFE)["paidCap"],2)
        self.assertEqual(shopping(s,MID)["paidCap"],4)
        self.assertEqual(shopping(dict(s,coins=2),MID)["buy"],0)

    def test_skip(self):
        with patch("stronghold.demo.subprocess.run",side_effect=AssertionError("不应启动细算")):
            for r in [1,5]:
                self.assertEqual(decide(state(self.q,r),2000)["verdict"],SAFE)
            weak=state(self.q,6)
            weak.update(active={},roster=state(self.q,1)["roster"])
            self.assertEqual(decide(weak,2000)["verdict"],RISK)
            blind=dict(state(self.q,6,True),active={},roster=weak["roster"])
            self.assertEqual(decide(blind,2000)["mass"][RISK],1)
            for r in [2,3,6,14,15]:
                self.assertEqual(decide(state(self.q,r),1)["verdict"],MID)
            self.assertIn("skip",decide(state(self.q,11),0)["detail"])
            self.assertIn("skip",decide(dict(state(self.q,6),mode="联机终极"),1500)["detail"])

    def test_timeout(self):
        with patch("stronghold.demo.subprocess.run",side_effect=TimeoutExpired(cmd="detail",timeout=.01)):
            out=decide(state(self.q,3),2000)
            self.assertIn("超时",out["detail"]["skip"])
            self.assertEqual(out["verdict"],MID)

    def test_wave_and_bounty(self):
        for r in [3,6,14,15]:
            s=state(self.q,r)
            detail=decide(s,5000)["detail"]
            self.assertNotIn("skip",detail)
            self.assertEqual(detail["count"],sum(g["count"] for g in s["groups"]))
            if r<=6:
                self.assertGreater(detail["loss"],0)
            if r==14:
                self.assertEqual(detail["qualify"],bool(detail["bossWin"] and detail["hp"]>1 and detail["effective"]>350))

    def test_maps_and_modes(self):
        for name in ("个人20","联机终极"):
            for r in (1,7,8,13,14,15):
                s = dict(state(self.q,2,True),round=r,mode=name,seen={},types=[])
                out,_ = plan(s)
                self.assertAlmostEqual(sum(out["mass"].values()),1,places=4)
                if r>=14:
                    self.assertEqual(out["verdict"],MID)
        s = dict(state(self.q,1),groups=[dict(id="源石虫",gate="下",count=1,first=3)])
        self.assertEqual(plan(s)[0]["verdict"],SAFE)
        s["roster"]=[dict(name="霜叶",uid=2,pos=[3,1])]
        with self.assertRaises(ValueError):
            plan(s)
