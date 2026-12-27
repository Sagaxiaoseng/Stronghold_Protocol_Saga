"""N20 m02，原位和反事实排阵。全部离线，不从个人战绩目录读取。"""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from stronghold.combat.boss_survival import Survival
from stronghold.combat.mech_summons import SummonMap
from stronghold.core.board import Board, TILES, reach
from stronghold.core.terrain import Terrain
from stronghold.strategy.end_turn import formation_plan, wave
from stronghold.strategy.ratings import counts, activated


def battle():
    names = "镜匠* 承曦格雷伊 棘刺 海沫* 旅骨* 蓝毒* 空弦 华法琳* 流明 黍 深靛 凛御银灰 维娜·维多利亚 逻各斯"
    positions = {2:[2,4],3:[4,4],4:[5,3],5:[4,3],6:[3,4],7:[3,3],9:[2,3],11:[4,2]}
    gear = {3:["谢拉格不融冰"],4:["汲取者之喙","乌萨斯呼吸器"],5:["精准狙击镜"],
            6:["伊比利亚骨刺刀","佣兵名牌"]}
    roster = [dict(name=name.rstrip("*"),elite=name.endswith("*"),uid=i,
                   pos=positions.get(i),facing="右",equipment=gear.get(i,[]))
              for i,name in enumerate(names.split(),1)]
    roster[3]["sellPrice"]=8
    return dict(round=14,mode="个人20",actualDifficulty=20,map="m02",protocol="小贾斯汀",
                types=["致命","折射"],custom={"维什戴尔":6,"赤刃明霄陈":5,"莫菲丝":5},
                bans=["叙拉古","阿戈尔","卡西米尔","莱塔尼亚","萨尔贡","助力","奇迹","不屈","聚合","奥术"],
                route="伊比利亚",layers={"灵巧":123,"伊比利亚":182,"精准":99,"远见":64},
                level=5,coins=3,life=4,roster=roster,free=0,store=[],upgradeCost=10,
                boss="boss_11",bossCenter=[8,3],bossSize=[3,5])


def audit(s):
    field = {u["uid"]:u for u in s["roster"] if u.get("pos")}
    poses = {i:(tuple(u["pos"]),u["facing"]) for i,u in field.items()}
    area = {i:reach(u,poses[i][0]) for i,u in field.items()}
    review = Survival(wave(s)[2],Board(s["map"]),field,activated(counts(s["roster"])),s["layers"])
    return review.score(poses,area,True)


class Summons(unittest.TestCase):
    def test_framed_tiles_allow_deployment_but_not_ground_enemies(self):
        for key in TILES:
            with self.subTest(map=key):
                board=Board(key)
                framed={p for p,t in board.grid.items() if t=="="}
                if key=="m02":
                    self.assertEqual(framed,{(2,2),(2,3),(3,2),(3,3)})
                for p in framed:
                    self.assertTrue(board.legal({"name":"海沫"},p))
                    self.assertTrue(board.legal({"name":"蓝毒"},p))
                self.assertTrue(framed.isdisjoint(board.walkable))
                for routes in board.variants.values():
                    for path in routes:
                        self.assertTrue(framed.isdisjoint(path))
                summons=SummonMap(board)
                for table in (summons.normal,summons.flood,summons.toward):
                    for cells in table.values():
                        self.assertTrue(framed.isdisjoint(cells))

    def test_framed_target_redirects_normal_but_cancels_flood_cell(self):
        tiles=SummonMap(Board("m02"))
        self.assertEqual(set(tiles.normal[3,3]),{(3,4),(4,3)})
        self.assertEqual(set(tiles.flood[4,3]),{(4,4),(5,3),(4,2)})

    def test_nearest_ground_and_cardinals(self):
        tiles=SummonMap(Board("m02"))
        self.assertEqual(tiles.normal[5,3],((5,3),))
        self.assertEqual(set(tiles.normal[3,2]),{(3,1),(4,2)})
        self.assertEqual(set(tiles.flood[5,3]),{(4,3),(5,4),(6,3)})
        self.assertIn((7,3),tiles.flood[6,3])
        self.assertNotIn((4,3),SummonMap(Board("m02",closed=[[4,3]])).flood[5,3])
        self.assertIn((7,3),SummonMap(Board("m10")).flood[6,3])
        self.assertIn((1,0),tiles.flood[1,1])
        self.assertEqual(tiles.toward[4,3],((4,2),))

    def test_damage_target_and_highest_block_are_independent(self):
        s=battle()
        s["roster"][5]["equipment"]=["蜂鸣器"]
        checks=audit(s)["summons"]
        self.assertEqual(checks["normal"]["uid"],6)
        self.assertEqual(checks["flood"]["uid"],4)
        s["roster"][0].update(pos=[5,4],equipment=["蜂鸣器"])
        checks=audit(s)["summons"]
        self.assertEqual(checks["flood"]["uid"],1)
        s["roster"][0]["equipment"]=[]
        self.assertEqual(audit(s)["summons"]["flood"]["uid"],4)
        s["roster"][3]["untargetable"]=True
        self.assertEqual(audit(s)["summons"]["flood"]["uid"],1)

    def test_actual_and_reserve(self):
        out=formation_plan(battle())
        old=out["before"]["survival"]
        self.assertIn(4,old["noHealing"])
        self.assertEqual(old["summons"]["normal"]["uid"],4)
        self.assertEqual(old["summons"]["maxBounces"],0)
        self.assertEqual(old["summons"]["flood"]["skipped"],[(5,2)])
        self.assertEqual([c["blocker"] for c in old["summons"]["flood"]["cells"] if c["lethal"]],[5])
        self.assertTrue(any("旅骨" in flag and "洪流" in flag for flag in old["flags"]))
        after=out["after"]
        self.assertEqual(after["active"]["伊比利亚"],6)
        self.assertEqual(after["active"]["聚合"],2)
        self.assertGreaterEqual(after["active"]["精准"],2)
        self.assertFalse(after["unblocked"] or after["miss"] or after["noAgility"])
        self.assertNotIn(4,after["unhealed"])
        check=after["survival"]
        self.assertNotIn(4,check["noHealing"])
        heal=next(v for v in check["regeneration"] if v["uid"]==4)
        self.assertEqual(heal["sources"],[8,9])
        self.assertAlmostEqual(heal["hpPerSecond"],145.76)
        self.assertGreater(check["rows"][4]["firstComboGap"],0)
        self.assertTrue(all(not c["lethal"] and c["support"] for c in check["summons"]["flood"]["cells"]))
        self.assertEqual(check["summons"]["armor"][0]["pos"],(6,3))

    def test_iberia_native_pair(self):
        s=battle()
        s["roster"].append(dict(uid=15,name="瑰盐",elite=False,equipment=[]))
        after=formation_plan(s)["after"]
        self.assertEqual([after["active"][b] for b in ("伊比利亚","精准","聚合")],[6,3,2])
        self.assertTrue(after["bluePoison"][0]["agile"] and after["bluePoison"][0]["bossHit"])
        regen=next(v for v in after["survival"]["regeneration"] if v["uid"]==4)
        self.assertEqual(regen["sources"],[9,15])

    def test_core_bounce_and_grass(self):
        s=dict(battle(),round=15,hidden="boss_14")
        checks=audit(s)["summons"]
        self.assertEqual(checks["maxBounces"],2)
        self.assertEqual(len(checks["armor"]),2)
        s.update(map="m09",roster=[s["roster"][3]])
        self.assertIsNone(audit(s)["summons"]["normal"])

    def test_passive_heal_survives_direct_heal_restriction(self):
        s=battle()
        board=Board("m04")
        s["layers"]["聚合"]=50
        team={i:s["roster"][i-1] for i in (4,8,9)}
        pos={4:(4,2),8:(1,2),9:(1,3)}
        areas={i:reach(u,pos[i]) for i,u in team.items()}
        def exposed(n):
            return Terrain(s,board,team,{"聚合":n}).evaluate(
                {p:i for i,p in pos.items()},areas,True)["exposed"][0]
        self.assertEqual(exposed(1)["sustain"],0)
        self.assertEqual(exposed(2)["medics"],0)
        self.assertEqual(exposed(2)["regeneration"],2)
        self.assertEqual(exposed(2)["sustain"],round((432+479)*.22,1))
        areas[9]=frozenset()
        self.assertEqual(exposed(2)["regeneration"],1)

    def test_live_check_only_on_same_round(self):
        from stronghold.live.terrain_guard import preflight
        hint=dict(expectedFormation=dict(map="m02",round=14,field=[[5,3,"海沫",True,"右"]]),
                  survival=audit(battle()))
        pilot=SimpleNamespace(reader=Mock(),map_profile={"map":"m02"},layout_hint=hint)
        with patch("stronghold.live.live_vision.Vision") as vision, \
             patch("stronghold.live.live_vision.skill_lit",return_value=False), \
             patch("stronghold.live.live_vision.normalized"), \
             patch("stronghold.live.placement.marker",side_effect=lambda im,b,p:p==(5,3)), \
             patch("stronghold.live.pilot.emit"):
            v=vision.return_value
            v.decision_overlay.return_value=False
            v.header.return_value=dict(round=14,actualDifficulty=20,life=4)
            v.text.side_effect=[("准备就绪",1),("展开",1),("剩余可放置角色：7",1)]*3
            with self.assertRaisesRegex(ValueError,"量变之械"):
                preflight(pilot,None)
            hint["expectedFormation"]["field"][0][0]=6
            with self.assertRaisesRegex(ValueError,"实际站位"):
                preflight(pilot,None)
            v.header.return_value["round"]=15
            preflight(pilot,None)


class Midgame(unittest.TestCase):
    def test_double_alchemist_can_play_under_six(self):
        s=battle()
        del s["bossCenter"],s["bossSize"]
        s.update(round=12,life=9,coins=0,layers={"灵巧":89,"伊比利亚":106,"精准":81,"远见":51},
                 groups=[dict(id="enemy_1422_lrsldr",count=4,first=2,spacing=4,gate="下",route=0)],
                 laneLoads={"下":1},confirmedSurplus=True)
        roster=[]
        for i,(name,xy) in enumerate(zip("承曦格雷伊 温蒂 海沫* 旅骨* 蓝毒* 空弦 流明 深靛 华法琳* 旅骨*".split(),
                                        (24,44,43,33,34,23,32,22,None,None)),1):
            roster.append(dict(uid=i,name=name.rstrip("*"),elite=name.endswith("*"),
                               facing="上" if xy==32 else "右",pos=list(divmod(xy,10)) if xy else None))
        roster[2]["sellPrice"]=8
        roster[4]["equipment"]=["伊比利亚骨刺刀"]
        s["roster"]=roster
        a=formation_plan(s)["after"]
        self.assertLess(a["active"]["伊比利亚"],6)
        self.assertEqual(a["slowLanes"]["下"],[4,10])
        self.assertFalse(a["unblocked"])
        self.assertEqual([u["target"] for u in a["alchemy"]],[3,3])
        self.assertEqual(sum(u["restEnd"]["伊比利亚"] for u in a["alchemy"]),36)
        s.update(laneLoads={},groups=[dict(id="enemy_1005_yokai",count=4,first=2,spacing=4,gate="下",route=0)])
        self.assertFalse(formation_plan(s,width=1,passes=1)["after"]["slowLanes"])
