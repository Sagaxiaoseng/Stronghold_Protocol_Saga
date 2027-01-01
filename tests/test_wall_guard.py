"""N20 m05 围墙只影响接敌，不禁用射程、叠层及支援。"""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
import numpy as np

from stronghold.core.board import Board
from stronghold.combat.estimate import fighter, plan
from stronghold.strategy.end_turn import formation_plan
from stronghold.strategy.position_guard import formation_key, ready_check
from stronghold.live.terrain_guard import preflight, wall_review
from stronghold.live.live_vision import markers, marker_layout, locate
from tests.test_n19_terrain import make


def scene(names):
    return make(4,names,"m05",active={},postMoveVerified=True,actualDifficulty=20,
                custom={"赤刃明霄陈":5},laneLoads={"上":1,"下":1})


class WallGuard(unittest.TestCase):
    def test_wall_is_deployable_but_not_a_lane(self):
        board=Board("m05")
        s=scene("镜匠*@43")
        u=s["roster"][0]
        self.assertTrue(board.legal(u,(4,3)))
        self.assertFalse(any((4,3) in p for routes in board.variants.values() for p in routes))
        self.assertEqual(fighter(u,s,board,[u])["block"],0)
        self.assertEqual(fighter(dict(u,pos=[5,3]),s,board,[u])["block"],3)
        result,_=plan(s,combat_only=True)
        self.assertEqual(set(result["coverage"]["unguarded"]),{"上","下"})
        self.assertTrue(any("围墙" in f for f in result["flags"]))

    def test_second_guard_does_not_hide_wasted_mirror(self):
        s=scene("镜匠*@43 仇白@52 卡达@53 陨星@54 艾丝黛尔@32 陨星@31")
        check=ready_check(s,formation_key(s,s["roster"]),s["laneLoads"])
        self.assertTrue(any("镜匠" in f and "围墙" in f for f in check["issues"]))
        result=formation_plan(s,width=1,passes=1)
        self.assertEqual(result["before"]["wallStranded"],[0])
        self.assertFalse(result["after"]["wallStranded"])
        self.assertEqual({c[0] for c in result["after"]["contacts"].values()},{0})
        self.assertTrue(result["after"]["sharedGuard"])
        s["roster"][0]["fixed"]=True
        locked=formation_plan(s,width=1,passes=1)
        self.assertEqual(locked["after"]["wallStranded"],[0])
        self.assertTrue(any("围墙" in f for f in locked["flags"]))

    def test_attacker_or_healer_can_keep_wall(self):
        for name in ("仇白","赤刃明霄陈","塞雷娅","陨星"):
            with self.subTest(name=name):
                s=scene(name+"@43 余@54")
                expected=formation_key(s,s["roster"])
                self.assertTrue(ready_check(s,expected,s["laneLoads"])["ready"])
                self.assertFalse(wall_review(Board("m05"),4,{(4,3)},expected))
                self.assertEqual(fighter(s["roster"][0],s,Board("m05"),s["roster"])["block"],0)
                result,_=plan(s,combat_only=True)
                self.assertEqual(set(result["coverage"]["stops"].values()),{(5,3)})

    def test_no_ground_enemy_no_block_requirement(self):
        s=scene("镜匠*@43")
        self.assertTrue(ready_check(s,formation_key(s,s["roster"]),{})["ready"])


class ShopMarkers(unittest.TestCase):
    def test_platform_is_only_available_after_opening(self):
        platform=marker_layout(dict(map="m03",opened=[[2,2]]))
        self.assertEqual(locate(450,220,"m03"),(None,None))
        for layout in (None,platform):
            self.assertEqual(locate(450,220,layout),("board",{"pos":[2,2]}))

    def test_bright_numerals_and_boss_shift(self):
        for boss in (False,True):
            with self.subTest(boss=boss):
                img=np.full((720,1152,3),220,dtype=np.uint8)
                for x,y in ((618 if boss else 586,180),(322 if boss else 286,410)):
                    img[y-9:y+10,x-9:x+10]=30
                    for dx in (-4,-1,2):  # III，字形很亮，但外圈仍暗
                        img[y-5:y+6,x+dx:x+dx+2]=250
                img[121:140,544:563]=30  # 深色空方块不能当作角标
                found=markers(img,"m05")
                self.assertEqual([(where,item) for _,_,where,item in found],
                                 [("bench",{"slot":3}),("board",{"pos":[4,3]})])


class PilotWall(unittest.TestCase):
    def check(self,r=4,tab="展开",hint=None,reviewed=None):
        pilot=SimpleNamespace(reader=Mock(),map_profile={"map":"m05"},shop_warning=None,
                              layout_hint=hint,shop=Mock())
        pilot.shop.freeze_state.return_value=False
        with patch("stronghold.live.live_vision.Vision") as vision, \
             patch("stronghold.live.live_vision.normalized"), \
             patch("stronghold.live.live_vision.skill_lit",return_value=False), \
             patch("stronghold.live.placement.marker",side_effect=lambda im,b,p:p==(4,3)):
            v=vision.return_value
            v.decision_overlay.return_value=False
            v.header.return_value=dict(round=r,actualDifficulty=20,life=17)
            v.text.side_effect=[("准备就绪",1),(tab,1)]
            v.scan.return_value=dict(screen="shop",round=r,store=[],coins=0)
            preflight(pilot,None,reviewed)

    def test_wall_manual_or_planned(self):
        with self.assertRaisesRegex(ValueError,"围墙"):
            self.check()
        self.check(reviewed=4)
        s=scene("仇白@43 余@54")
        hint=dict(expectedFormation=formation_key(s,s["roster"]))
        self.check(hint=hint)
        hint["expectedFormation"]["field"][0][2]="镜匠"
        with self.assertRaisesRegex(ValueError,"镜匠"):
            self.check(hint=hint)
        hint["expectedFormation"]["round"]=3
        with self.assertRaisesRegex(ValueError,"未确认姓名"):
            self.check(hint=hint)

    def test_midgame_last_shop_rechecked(self):
        # 未确认是否已持有山或电话时仍提示锡人，不能只凭一张商店截图阻止准备。
        with patch("stronghold.live.pilot.last_shop_warning",return_value="锡人可锁") as warning, \
             patch("stronghold.live.pilot.emit") as emit:
            self.check(6,"收起")
            emit.assert_called_once_with(dict(reviewFreeze="锡人可锁"))
            warning.assert_called_once()
