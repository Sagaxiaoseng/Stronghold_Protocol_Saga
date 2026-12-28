"""N20 炎灵巧实战回放。比较同一阵容重排前后的路径和仇恨。"""
import unittest
from stronghold.combat.boss_aggro import deployment_order
from stronghold.core.board import Board, reach
from stronghold.strategy.end_turn import formation_plan
from stronghold.strategy.position_guard import ground_windows
from tests.test_n18_position import state


def scene(n, **kw):
    opts = dict(custom={"赤刃明霄陈":5}, map="m12", round=n, boss="boss_7", hidden="boss_9",
                route="炎灵巧", actualDifficulty=20, layers={"灵巧":218, "炎":315, "迅捷":81})
    opts.update(kw)
    names = "赤刃明霄陈* 仇白* 风絮* 塞雷娅 帕拉斯 烛煌 W* 黍"
    presets = {12:"32右 31右 33下 34下 21右 24右 14右 41右",
               14:"54右 63右 44下 34右 33下 32右 23右 41右",
               15:"41右 53右 32右 33下 31右 52右 22右 51右"}
    s = state(names, **opts)
    for unit, pos in zip(s["roster"], presets[n].split()):
        unit.update(pos=[int(pos[0]), int(pos[1])], facing=pos[2])
    return s


class Confluence(unittest.TestCase):
    def test_blockers_and_observed_stops(self):
        board = Board("m12")
        unit = dict(name="赤刃明霄陈", facing="上", elite=True)
        area = reach(unit, (3,2))
        def windows(point, marked=None):
            return ground_windows(board, ["上","下"], {(3,2):1, point:2}, {1,2}, 1, area, marked or {})
        self.assertEqual(windows((2,3)), {"上":1,"下":1})
        self.assertEqual(windows((3,4)), {"上":0,"下":1})
        self.assertEqual(windows((2,3), {"下":[5,1]}), {"上":1,"下":0})

    def test_turn_and_move_line_together(self):
        s = scene(12, laneLoads={"上":1, "下":1})
        out = formation_plan(s, width=1)
        self.assertEqual(out["before"]["chenLanes"][1], {"上":0,"下":0})
        self.assertEqual(out["after"]["chenLanes"][1], {"上":1,"下":1})
        self.assertFalse(out["after"]["unblocked"])
        self.assertFalse(out["after"]["backlineFirst"])
        self.assertNotIn(1, out["after"]["noAgility"])
        self.assertNotIn(1, out["after"]["unhealed"])

    def test_fixed_facing_and_no_ground_wave(self):
        s = scene(12, laneLoads={"上":1, "下":1})
        s["roster"][0]["fixed"] = True
        out = formation_plan(s, width=1, passes=1)
        self.assertEqual(next(u[2:] for u in out["units"] if u[0]==1), [3,2,"右"])
        empty = formation_plan(dict(s, laneLoads={}), width=1, passes=1)
        self.assertFalse(empty["after"]["chenLanes"])


class BossTargets(unittest.TestCase):
    def test_lower_row_then_rightmost(self):
        poses = {3:((7,4),"上"), 1:((2,1),"右"), 9:((1,1),"下"), 5:((3,4),"下")}
        self.assertEqual(deployment_order(poses), [5,3,9,1])

    def test_sami_double_and_column(self):
        out = formation_plan(scene(14), width=1)
        old = out["before"]["survival"]["aggro"]
        new = out["after"]["survival"]["aggro"]
        self.assertEqual(old["normal"], [8])
        self.assertEqual(old["half"], [8,6])
        self.assertIn(3, old["columnRisk"])
        self.assertLess(new["penalty"], old["penalty"])
        self.assertEqual(len(set(new["columns"])), 2)
        self.assertFalse({1,2,3,6}.intersection(new["half"]))
        self.assertFalse(set(new["half"]).intersection(out["after"]["survival"]["noHealing"]))
        self.assertNotIn(1,new["columnRisk"])
        self.assertNotIn(1,out["after"]["unhealed"])
        self.assertNotIn(1, out["after"]["miss"])
        self.assertNotIn(1, out["after"]["noAgility"])

    def test_taunt_and_current_targetability(self):
        s = scene(14)
        for unit in s["roster"]:
            unit["fixed"] = True
        s["roster"][3]["equipment"] = ["蜂鸣器"]
        s["roster"][7]["equipment"] = ["伪装服"]
        def aggro():
            return formation_plan(s, width=1)["after"]["survival"]["aggro"]
        self.assertEqual(aggro()["half"], [4,8])
        s["roster"][3]["untargetable"] = True
        self.assertEqual(aggro()["half"], [8,6])
        for unit in s["roster"]:
            unit["untargetable"] = True
        self.assertFalse(aggro()["targets"])

    def test_gun_defense_first_and_tie(self):
        s = scene(15)
        for unit in s["roster"]:
            unit["fixed"] = True
        s["roster"][6]["currentDef"] = 1200  # 左侧 W，冲锋经过风絮和烛煌
        info = formation_plan(s, width=1)["after"]["survival"]["aggro"]
        self.assertEqual(info["target"], 7)
        self.assertEqual(set(info["chargeRisk"]), {3,6})
        s["roster"][7]["currentDef"] = 1200
        tied = formation_plan(s, width=1)["after"]["survival"]["aggro"]
        self.assertEqual(tied["target"], 8)
        self.assertEqual(set(tied["tied"]), {7,8})
        s["roster"][0]["equipment"] = ["蜂鸣器"]
        self.assertEqual(formation_plan(s, width=1)["after"]["survival"]["aggro"]["target"], 8)
        other = formation_plan(dict(s, hidden="boss_8"), width=1)
        self.assertIsNone(other["after"]["survival"]["aggro"])
