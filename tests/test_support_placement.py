"""复现单人 20 R8 高低频朝向、重构体、铃兰和海沫。"""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from stronghold.combat.boss_position import hitbox, suzuran_covers
from stronghold.core.board import Board, reach
from stronghold.live.trade_receipt import slots
from stronghold.live.terrain_guard import preflight
from stronghold.market.roll_policy import prepare
from stronghold.strategy.end_turn import formation_plan, rest_growth
from stronghold.strategy.position_guard import formation_key, ready_check
from stronghold.strategy.reconstruction import observed
from tests.test_market_guards import state


def round8():
    s=state("风絮 Mon3tr 海沫 仇白 陨星* 余 卡达 华法琳",
            map="m04",route="炎灵巧",level=4,coins=0,life=22,actualDifficulty=20,
            round=8,hires=6,types=["致命","频次"],custom={"赤刃明霄陈":5},
            bans="卡西米尔 谢拉格 莱塔尼亚 乌萨斯 维多利亚 精准 坚守 远见 奥术".split(),
            layers={"灵巧":56,"炎":9,"投资人":4,"叙拉古":3},boss="boss_1")
    for u,pt in zip(s["roster"],["22","13","23","33","12","32","11","21"]):
        u.update(pos=list(map(int,pt)),facing="上" if pt=="21" else "右")
    return s


def central():
    s=round8()
    wind,m3=s["roster"][:2]
    wind["pos"],m3["pos"]=m3["pos"],wind["pos"]
    return s


class SupportPlacement(unittest.TestCase):
    def test_preflight_never_infers_deployment_from_target(self):
        s=central()
        occupied={tuple(u["pos"]) for u in s["roster"]}|{(4,3)}
        crystal=dict(owner=2,pos=[4,3],status="deploy")
        hint=dict(expectedFormation=formation_key(s,s["roster"]),reconstructions=[crystal])
        pilot=SimpleNamespace(reader=None,map_profile={"map":"m04"},layout_hint=hint)
        with patch("stronghold.live.live_vision.Vision") as vision, \
             patch("stronghold.live.live_vision.normalized"), \
             patch("stronghold.live.live_vision.skill_lit",return_value=False), \
             patch("stronghold.live.placement.marker",side_effect=lambda im,b,p:p in occupied), \
             patch("stronghold.live.pilot.emit"):
            v=vision.return_value
            v.decision_overlay.return_value=False
            v.header.return_value=dict(round=8,actualDifficulty=20,life=22)
            v.text.side_effect=[("准备就绪",1),("展开",1)]*2+[("剩余可放置角色：0",1)]
            with self.assertRaisesRegex(ValueError,"重构体"):
                preflight(pilot,None)
            crystal["status"]="placed"
            preflight(pilot,None)

    def test_warfarin_prefers_fast_target_and_opens_summon_space(self):
        s=round8()
        result=formation_plan(s)
        self.assertEqual(result["before"]["warfarin"],[[8,1,1]])
        self.assertIsNone(result["before"]["reconstructions"][0]["pos"])
        self.assertEqual(result["after"]["warfarin"],[[8,4,10]])
        units={i:dict(name=n,pos=(x,y),facing=d) for i,n,x,y,d in result["units"]}
        m=units[2]
        pos=tuple(result["after"]["reconstructions"][0]["pos"])
        self.assertIn(pos,reach(m,m["pos"]))
        self.assertNotIn(pos,{u["pos"] for u in units.values()})
        self.assertTrue(Board("m04").legal(dict(name="余"),pos))

    def test_known_reconstruction_occupies_tile_without_changing_deploy_count(self):
        s=central()
        s["reconstructions"]=[dict(owner=2,pos=[4,3])]
        self.assertEqual(observed(s),{2:(4,3)})
        result=formation_plan(s)
        self.assertEqual(len(result["units"]),8)
        self.assertNotIn([4,3],[u[2:4] for u in result["units"]])
        self.assertEqual(result["after"]["reconstructions"][0]["status"],"placed")
        self.assertFalse(slots(s))
        s["roster"][1]["facing"]="左"
        with self.assertRaises(ValueError):
            observed(s)

    def test_slot_consumes_bench_and_unverified_summon_blocks_ready(self):
        s=central()
        s.update(reconstructions=[dict(owner=2,slot=3)],postMoveVerified=True)
        self.assertEqual(slots(s),{3})
        p=prepare(s,dict(round=8,weights={"仇白":95},rolls=0))
        self.assertEqual(p["bench"],1)
        guard=ready_check(s,formation_key(s,s["roster"]),{})
        self.assertTrue(any("重构体" in x for x in guard["issues"]))
        s["roster"].append(dict(uid=9,name="角峰",slot=3))
        with self.assertRaises(ValueError):
            slots(s)

    def test_no_inference_from_arbitrary_extra_slot(self):
        s=round8()
        self.assertEqual(slots(s),set())
        for entry in (dict(owner=1,slot=3),dict(owner=2,pos=[4,3]),dict(owner=2,pos=[2,2]),
                      dict(owner=2,pos=[2,4]),dict(owner=2,pos=[2,3],slot=1),dict(owner=2,slot=True)):
            with self.subTest(entry=entry), self.assertRaises(ValueError):
                observed(dict(s,reconstructions=[entry]))

    def test_sea_sale_only_below_cap_with_surplus(self):
        s=round8()
        s["confirmedSurplus"]=True
        u=s["roster"][2]
        for elite,price,expected in ((False,3,[3]),(False,4,[]),(True,7,[3]),(True,8,[])):
            u.update(elite=elite,sellPrice=price)
            self.assertEqual(formation_plan(s)["after"]["saleGrowth"],expected)
        u.update(sellPrice=1)
        s["life"]=1
        self.assertFalse(formation_plan(s)["after"]["saleGrowth"])

    def test_wind_counts_only_active_bonds(self):
        from collections import Counter
        for yan,care,expected in ((2,1,0),(3,1,16),(2,2,16),(3,2,32)):
            have=Counter(炎=yan,聚合=care)
            self.assertEqual(rest_growth({1:"风絮"},{1:1},{1},have,10),expected)

    def test_last_round_can_replace_m3_with_a_damage_dealer(self):
        s=state("风絮 余 仇白* 华法琳 Mon3tr 赤刃明霄陈",round=15,map="m04",
                actualDifficulty=20,route="炎灵巧",custom={"赤刃明霄陈":5},
                layers={"炎":347,"灵巧":131},boss="boss_15",maxBoard=5,
                reconstructions=[dict(owner=5,pos=[4,3])])
        for u,pt in zip(s["roster"],["12","42","33","23","22"]):
            u.update(pos=list(map(int,pt)),facing="右")
        s["roster"][-1]["slot"]=10
        result=formation_plan(s,width=1)
        self.assertEqual(result["after"]["reconstructions"],[dict(owner=5,status="withdraw")])
        self.assertTrue(result["after"]["finishers"][0]["hit"])
        self.assertEqual(result["after"]["finishers"][0]["uid"],6)

    def test_suzuran_transition_from_rest_to_hidden_boss(self):
        s=state("风絮 余 仇白* 华法琳 铃兰 赤刃明霄陈",round=13,map="m04",
                actualDifficulty=20,route="炎灵巧",custom={"赤刃明霄陈":5},
                layers={"炎":347,"灵巧":131},boss="boss_1")
        before=dict(s["layers"])
        audit=formation_plan(s)["after"]
        self.assertEqual(audit["suzuran"],[dict(uid=5,target=3,nextRest={"炎":12,"灵巧":12})])
        self.assertEqual(before,s["layers"])
        audit=formation_plan(dict(s,round=15,boss="boss_15"))["after"]
        self.assertEqual(audit["suzuran"],[dict(uid=5,skill3Hit=True,approxRadius=3)])
        self.assertTrue(audit["finishers"][0]["hit"])
        self.assertTrue(audit["finishers"][0]["agile"])
        area=hitbox([8,3],[3,5])
        self.assertTrue(suzuran_covers((3,1),area))
        self.assertFalse(suzuran_covers((2,1),area))
