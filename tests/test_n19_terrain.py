"""N19 的原站位与准备前复核。无需游戏窗口、Maa 会话或本机战绩。"""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from stronghold.combat.estimate import unit_work
from stronghold.core.terrain import Terrain, blast_zone, field_report
from stronghold.live.terrain_guard import review_tiles
from stronghold.strategy.position_guard import ready_check, formation_key
from stronghold.strategy.end_turn import formation_plan
from stronghold.core.board import Board


def make(r, names, layout="m10", **kw):
    s=dict(round=r, map=layout, level=2 if r<=4 else 4, coins=0, life=19,
           actualDifficulty=19, mode="个人20", protocol="小贾斯汀", layers={}, bans=[],
           custom={}, roster=[], types=["持续","元素"])
    for i,e in enumerate(names.split()):
        n,p=e.split('@')
        s["roster"].append(dict(uid=i, name=n.rstrip('*'), elite=n.endswith('*'),
                                pos=list(map(int,p)) if p else None, facing="右"))
    s.update(kw)
    return s


t3="拉普兰德@41 拉普兰德@31 镜匠@42 野鬃@21 褐果@12"
t4=t3+" 深靛@32 安哲拉@23 渡桥@22"
t8="拉普兰德*@31 镜匠*@34 华法琳@22 空弦@32 伺夜@33 远牙@12 铃兰@13 W@23 渡桥@ 褐果@ 凯瑟琳@ 灰喉@ 旅骨@"


def audit(s):
    return field_report(s, Board(s["map"]), s["roster"], {})


class TerrainTests(unittest.TestCase):
    def test_splash_is_clipped_and_can_be_overridden(self):
        b = Board("m10")
        self.assertEqual(blast_zone({}, b), {(x,y) for x in (3,4,5) for y in (1,2)})
        self.assertEqual(len(blast_zone({"artilleryCenters":[[4,3]]}, b)), 9)
        self.assertFalse(blast_zone({"artilleryCenters":[]}, b))

    def test_early_dual_lane_replay(self):
        for r, names, hits in [(3,t3,3), (4,t4,4)]:
            with self.subTest(r=r):
                s = make(r, names, postMoveVerified=True)
                s["roster"][2]["facing"] = "下"
                plan = formation_plan(s, width=2, passes=1)
                self.assertEqual(len(plan["before"]["artilleryExposed"]), hits)
                self.assertTrue(any(i["medics"] for i in plan["before"]["terrain"]["exposed"]))
                check = ready_check(s, formation_key(s,s["roster"]), plan["lanes"])
                self.assertFalse(check["ready"])
                self.assertTrue(any("炮击" in m for m in check["issues"]))
                self.assertEqual(plan["after"]["artilleryExposed"], [])
                self.assertFalse(plan["after"]["unblocked"])
                self.assertFalse(plan["after"]["unhealed"])
                self.assertTrue(any(row[2] in (1,2) and row[3]==1 for row in plan["units"]))

    def test_pinned_exposure_remains_visible(self):
        s = make(3, t3)
        s["roster"][0]["fixed"] = True
        p = formation_plan(s,width=2,passes=1)
        self.assertIn(0, p["after"]["artilleryExposed"])
        self.assertTrue(any("炮击区" in x for x in p["flags"]))

    def test_late_requires_real_survival_margin(self):
        s = make(10, "空弦@32 华法琳@22 流明@23 铃兰@13")
        row = audit(s)["exposed"][0]
        self.assertTrue(row["stable"])
        self.assertEqual(audit(s)["cost"], 0)
        s["round"] = 4
        self.assertTrue(audit(s)["unsafe"])
        s["round"] = 10
        s["roster"][0]["currentHp"] = 300
        self.assertTrue(audit(s)["unsafe"])
        s["roster"][0].pop("currentHp")
        s["roster"][0]["equipment"] = ["虹彩活血饮料"]
        self.assertTrue(audit(s)["unsafe"])
        self.assertTrue(audit(make(12,"空弦@32"))["unsafe"])

    def test_ore_and_hidden_are_distinct(self):
        s = make(4,"空弦@42","m04")
        self.assertEqual(audit(s)["exposed"][0]["bleedPerSecond"], 70)
        self.assertTrue(audit(s)["unsafe"])
        p = formation_plan(make(4,"拉普兰德@ 拉普兰德@ 褐果@ 空弦@", "m04"),width=2,passes=1)
        self.assertFalse(p["after"]["terrain"]["exposed"])
        s = make(4,"空弦@43 拉普兰德@51","m09")
        self.assertEqual(audit(s)["hidden"], [0])
        self.assertFalse(audit(s)["exposed"])
        self.assertEqual(audit(make(4,"空弦@43","m09",artilleryCenters=[[4,3]]))["unsafe"],1)

    def test_archer_and_warfarin_chain(self):
        p = formation_plan(make(8,t8,layers={"远见":22,"精准":9,"叙拉古":12,"助力":12}), width=2, passes=1)
        self.assertTrue(p["before"]["archers"][0]["wasted"])
        self.assertFalse(p["after"]["artilleryExposed"])
        self.assertFalse(p["after"]["unblocked"])
        a = p["after"]["archers"][0]
        self.assertFalse(a["wasted"])
        self.assertEqual(a["target"],4)
        self.assertEqual(a["nextRest"], {"精准":6,"远见":3,"叙拉古":3})
        self.assertIn([2,3], [row[:2] for row in p["after"]["warfarin"]])
        last = formation_plan(make(15,t8), width=2, passes=1)
        self.assertFalse(any(a.get("nextRest") for a in last["after"]["archers"]))

    def test_enemy_terrain_depends_on_first_contact(self):
        enemy = dict(fly=False, block=1, aspd=100, interval=1, speed=1, damage=["PHYSIC"],
                     atk=240, hp=3000, res=0)
        enemy["def"]=0
        tower = dict(pos=(1,2), name="深靛", med=False, block=0, box={(5,2)}, arts=True,
                     pierce=1, atk=300, rate=1, skill="", extra_arts=0)
        b = Board("m09")
        def work(board, team, terrain=True):
            danger=Terrain({"round":4},board,{}, {}) if terrain else None
            return unit_work(team,enemy,board.lanes["下"],board.paths["下"],terrain=danger)
        self.assertIn("无有效火力", work(b,[tower])[2])
        self.assertNotIn("无有效火力", work(b,[tower],False)[2])
        self.assertEqual(work(b,[tower])[3],work(b,[tower],False)[3])
        tank = dict(tower, pos=(5,3), defense=0, block=2, hp=1000)
        self.assertNotIn("无有效火力", work(b,[tower,tank])[2])
        b = Board("m04")
        self.assertNotIn("前排承压", work(b,[dict(tank,pos=(5,2))])[2])
        self.assertIn("前排承压", work(b,[dict(tank,pos=(3,2))])[2])
        self.assertEqual(enemy["atk"],240)
        risk = {"shotEstimate":800,"terrainDps":44.4,"sustain":120}
        self.assertIn("炮击与接敌叠加", work(Board("m10"),[dict(tank,pos=(3,1),hazard=risk)])[2])

    def test_review_tiles(self):
        for r in (1, 4, 6, 10):
            self.assertTrue(review_tiles({"map":"m10"}, r, {(3,2)})["issues"])
        self.assertFalse(review_tiles({"map":"m10"}, 10, {(3,2)}, {(3,2)})["issues"])
        self.assertTrue(review_tiles({"map":"m04"}, 6, {(4,2)})["issues"])
        self.assertFalse(review_tiles({"map":"m09"}, 3, {(4,3)})["issues"])


class PilotTests(unittest.TestCase):
    def try_click(self, occupied, remaining, r=3, cmd="1070 92", hint=None, pending=None):
        from stronghold.live.pilot import Pilot
        fake = SimpleNamespace(reader=Mock(), before_input=Mock(), click=self.click,
                               map_profile={"map":"m10"},layout_hint=hint,shop_warning=pending)
        with patch("stronghold.live.live_vision.Vision.header",
                   return_value={"actualDifficulty":19,"round":r,"life":17}), \
             patch("stronghold.live.live_vision.Vision.text",
                   side_effect=[("准备就绪",.99), ("展开",.99),(f"剩余可放置角色：{remaining}",.99)]), \
             patch("stronghold.live.live_vision.normalized"), \
             patch("stronghold.live.placement.marker",side_effect=lambda im,b,p:p in occupied), \
             patch("stronghold.live.pilot.emit"), patch("stronghold.live.pilot.time.sleep"):
            Pilot.action(fake, cmd)

    def setUp(self):
        self.click = Mock()

    def test_raw_ready_does_not_bypass(self):
        with self.assertRaisesRegex(ValueError, "炮击"):
            self.try_click({(3,1),(4,2)}, 6)
        with self.assertRaisesRegex(ValueError, "部署位"):
            self.try_click({(2,1)}, 6)
        with self.assertRaisesRegex(ValueError, "回合"):
            self.try_click({(2,1)}, 7, r=None)
        with self.assertRaisesRegex(ValueError, "复核回合"):
            self.try_click({(3,1)}, 7, cmd="ready-reviewed 2")
        self.click.assert_not_called()
        self.try_click({(2,1)}, 7)
        self.click.assert_called_once()

    def test_late_margin_must_match_current_placement(self):
        hint = {"expectedFormation":{"map":"m10","round":10,"field":[[3,2,"空弦",False,"右"]]},
                "terrain":{"exposed":[{"pos":[3,2],"stable":True,"unsafe":False}]}}
        with self.assertRaisesRegex(ValueError,"炮击"):
            self.try_click({(3,2)}, 7, r=11, hint=hint)
        with self.assertRaisesRegex(ValueError,"实际站位"):
            self.try_click({(2,1)}, 7, r=10, hint=hint)
        self.click.assert_not_called()
        self.try_click({(3,2)}, 7, r=10, hint=hint)
        self.click.assert_called_once()

    def test_agility_warning_survives_closing_shop(self):
        from stronghold.live.pilot import last_shop_warning
        obs=dict(screen="shop",round=3,coins=0,remaining=5,
                 store="萨尔贡浓茶 锡人 承曦格雷伊 安哲拉 陨星".split())
        note=last_shop_warning(obs,False)
        self.assertIn("陨星",note)
        self.assertIsNone(last_shop_warning(obs,True))
        self.assertIsNone(last_shop_warning(dict(obs,store=["陨星","陨星"]),False))
        with self.assertRaisesRegex(ValueError,"双灵巧"):
            self.try_click({(2,1)},7,pending=(3,note))
        self.click.assert_not_called()
        self.try_click({(2,1)},7,r=4,pending=(3,note))
        self.click.assert_called_once()

