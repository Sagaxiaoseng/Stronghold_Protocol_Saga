"""用模拟会话和本机历史截图检查实名拖动，测试从不连接游戏窗口。"""
import unittest
from unittest.mock import Mock, patch

from stronghold.paths import LOCAL, LOCAL_HISTORY, MAA_MODELS, MAA_PACKAGES
from stronghold.core.board import Board
from stronghold.live.live_vision import Vision, skill_lit
from stronghold.live.placement import (
    align_gear_drag, gear_drop_point,
    Verified, slot, center, marker, face, detail, gear_modal, replace_point, command,
)
from stronghold.live._cv import cv2
import numpy as np


class InputGuard(unittest.TestCase):
    def setUp(self):
        self.pilot=Mock()
        self.board=Board("m10")
        self.flow=Verified(self.pilot,self.board)

    def test_coordinate_layout(self):
        self.assertEqual(slot("b10"),10)
        self.assertEqual(slot("42"),(4,2))
        self.assertEqual(center(self.board,slot("b4")),(391,574))
        self.assertEqual(center(self.board,slot("42")),(656,345))
        self.assertLess(center(self.board,(1,2))[1],center(self.board,(2,2))[1])
        for item in ("00","18","b0","b11","b4x","8","-1"):
            with self.assertRaises(ValueError):
                slot(item)

    def test_hidden_core_header_requires_both_labels(self):
        for token,title,number in [
            ("14",None,14),("??","回合??",15),("？？","回合？？",15),
            ("??","回合14",None),("?",None,None)
        ]:
            with self.subTest(token=token,title=title):
                v=Vision(Mock())
                v.text=Mock(side_effect=[("规程等级19",.99),(token,.98)]
                            + ([(title,.94)] if title else []) + [("6",.99)])
                self.assertEqual(v.header(None),dict(actualDifficulty=19,round=number,life=6))
                life=(724,16,749,38) if number==15 else (701,16,727,38)
                v.text.assert_called_with(None,life)

    def test_gear_foot_preserves_elevation_and_does_not_shift_taps(self):
        board=Board("m06")
        for pos,point,foot in [((3,2),(576,345),(576,372)),((3,3),(576,261),(576,288)),
                               (5,(484,574),(484,595))]:
            self.assertEqual(center(board,pos),point)
            self.assertEqual(gear_drop_point(pos,point),foot)

    def test_raw_gear_drags_land_on_feet_and_skip_other_views(self):
        self.pilot.map_profile={"map":"m06"}
        img=np.zeros((720,1152,3),np.uint8)
        points={(3,2):(577,345),(3,3):(576,261),5:(487,574)}
        def detect(img,board,pos):
            return points.get(pos)
        with (patch("stronghold.live.placement.read_label",
                    side_effect=lambda r,img,b: "展开" if b[0]==1051 else "准备就绪") as label,
              patch("stronghold.live.placement.marker",side_effect=detect)):
            for drag,foot in [([573,491,573,351,725],[577,372]),
                              ([664,493,577,351,718],[577,372]),
                              ([664,493,576,272],[576,288]),
                              ([841,495,480,595,805],[487,595])]:
                self.assertEqual(align_gear_drag(self.pilot,img,drag),drag[:2]+foot+drag[4:])
            with self.assertRaisesRegex(ValueError,"唯一干员"):
                align_gear_drag(self.pilot,img,[573,491,340,351])
            move=[575,574,575,351,510]
            self.assertIs(align_gear_drag(self.pilot,img,move),move)
            label.side_effect=None
            label.return_value="收起"
            self.assertIs(align_gear_drag(self.pilot,img,drag),drag)
            label.return_value=""
            with self.assertRaisesRegex(ValueError,"收店备战"):
                align_gear_drag(self.pilot,img,drag)

    def test_open_shop_upward_drag_cannot_be_counted_as_a_sale(self):
        img=np.zeros((720,1152,3),np.uint8)
        with patch("stronghold.live.placement.read_label",side_effect=["收起","准备就绪"]):
            with self.assertRaisesRegex(ValueError,"sellplan"):
                align_gear_drag(self.pilot,img,[845,465,845,276,360])

    def test_equip_wrong_slot_never_retries(self):
        self.flow=Verified(self.pilot,Board("m06"))
        self.flow.frame=Mock(return_value=(Mock(),Mock()))
        self.flow.stable=self.flow.frame
        self.flow.at=Mock(return_value=(Mock(),(577,345)))
        self.flow.click=Mock()
        self.flow.dismiss=Mock()
        self.flow.drag=Mock()
        self.flow.inspect=Mock(return_value=(None,None))
        with (patch("stronghold.live.placement.time.sleep"),
              patch("stronghold.live.placement.in_detail",return_value=True),
              patch("stronghold.live.placement.read_label",return_value="伊比利亚骨刺刀")):
            with self.assertRaisesRegex(ValueError,"禁止自动重试"):
                self.flow.equip(2,(3,2),"空弦","伊比利亚骨刺刀")
        self.flow.drag.assert_called_once_with(self.flow.at.return_value[0],(579,493),(577,372),720)
        self.assertEqual(self.flow.inspect.call_count,2)

    def test_bounty_visible_or_collapsed_blocks_a_lit_skill(self):
        img=np.zeros((720,1152,3),np.uint8)
        v=Vision(Mock())
        cv2.circle(img,(1111,189),33,(226,235,2),2)
        self.assertTrue(skill_lit(img))
        for screen,word,roi in [("bounty","悬赏决策",np.s_[22:64,145:280]),
                                ("decision","正在决策…",np.s_[330:389,1030:1092])]:
            overlay=img.copy()
            overlay[roi]=(226,235,2)
            v.text=Mock(return_value=(word,.95))
            obs=v.scan(overlay)
            self.assertEqual((obs["screen"],obs["protocolSkill"]),(screen,"blocked"))
            with self.assertRaisesRegex(ValueError,"悬赏"):
                v.check_skill(overlay,9)
        v.header=Mock(return_value=dict(round=9,life=6,actualDifficulty=19))
        with self.assertRaisesRegex(ValueError,"回合"):
            v.check_skill(img,10)
        v.text=Mock(side_effect=[("准备就绪",.96),("展开",.95)]*2)
        self.assertEqual(v.check_skill(img,9)["round"],9)
        img[150:189,1071:1111]=0
        self.assertFalse(skill_lit(img))
        with self.assertRaisesRegex(ValueError,"指令可用"):
            v.check_skill(img,9)

    def test_named_confirmation(self):
        a="萨尔贡浓茶"
        b="虹彩活血饮料"
        new="瓶装烈性反应"
        args=("佩佩",new,b)
        self.assertEqual(replace_point(("佩佩",new,(a,b)),*args),(1026,550))
        self.assertEqual(replace_point(("佩佩",new,(b,a)),*args),(810,550))
        for modal in (("空弦",new,(b,a)),("佩佩",a,(b,a)),("佩佩",new,(b,b)),("佩佩",new,(a,a))):
            with self.assertRaises(ValueError):
                replace_point(modal,*args)

    def test_change_between_frames_never_clicks(self):
        self.flow.frame=Mock(return_value=(Mock(),Mock()))
        self.flow.observe=Mock()
        before=("佩佩","瓶装烈性反应",("萨尔贡浓茶","虹彩活血饮料"))
        after=("佩佩","瓶装烈性反应",("虹彩活血饮料","萨尔贡浓茶"))
        with (patch("stronghold.live.placement.gear_modal",side_effect=[before,after]),
              patch("stronghold.live.placement.time.sleep")):
            with self.assertRaisesRegex(ValueError,"两帧"):
                self.flow.confirm("佩佩","瓶装烈性反应","虹彩活血饮料")
        self.pilot.click.assert_not_called()

    def test_only_explicit_replacement_and_named_move(self):
        with patch.object(Verified,"equip") as cmd:
            command(self.pilot,"replace m10 2 42 佩佩 瓶装烈性反应 虹彩活血饮料")
            cmd.assert_called_once_with(2,(4,2),"佩佩","瓶装烈性反应","虹彩活血饮料")
        with patch.object(Verified,"move") as cmd:
            command(self.pilot,"place m10 b10 12 右 陨星")
            cmd.assert_called_once_with(10,(1,2),"陨星","右",None)
        for token in ("unequip 佩佩","replace m10 1 42 佩佩 新装备","equip m10 1 42 空弦 不存在"):
            with self.assertRaises(ValueError):
                command(self.pilot,token)
        self.pilot.click.assert_not_called()

    def test_missing_slot_and_bad_source_stop_before_drag(self):
        self.flow.inspect=Mock(return_value=("虹彩活血饮料",None))
        self.flow.drag=Mock()
        with self.assertRaises(ValueError):
            self.flow.equip(1,(4,2),"佩佩","瓶装烈性反应","虹彩活血饮料")
        self.flow.inspect.side_effect=ValueError("名字不匹配")
        with self.assertRaises(ValueError):
            self.flow.move(2,(4,2),"佩佩","右")
        self.flow.drag.assert_not_called()

    def test_unreadable_gear_is_not_an_empty_slot(self):
        img=np.zeros((720,1152,3),np.uint8)
        img[489:543,22:24]=255
        with patch("stronghold.live.placement.Vision.detail_name",return_value="佩佩"), patch(
                "stronghold.live.placement.read_label",return_value=""):
            with self.assertRaisesRegex(ValueError,"未核实名称"):
                detail(Mock(),img)

    def test_replace_reads_final_owner_and_preserved_gear(self):
        dst=(4,2)
        old=("萨尔贡浓茶","虹彩活血饮料")
        new="瓶装烈性反应"
        img=Mock()
        self.flow.frame=Mock(return_value=(Mock(),img))
        self.flow.stable=self.flow.frame
        self.flow.at=Mock(return_value=(Mock(),(656,345)))
        self.flow.click=Mock()
        self.flow.dismiss=Mock()
        self.flow.drag=Mock()
        self.flow.confirm=Mock()
        self.flow.inspect=Mock(side_effect=[old,(new,old[0]),old,(new,"坚守盾牌")])
        with (patch("stronghold.live.placement.time.sleep"),
              patch("stronghold.live.placement.in_detail",return_value=True),
              patch("stronghold.live.placement.read_label",return_value=new)):
            result=self.flow.equip(2,dst,"佩佩",new,old[1])
            self.assertTrue(result["verified"])
            self.flow.drag.assert_called_once_with(self.flow.at.return_value[0],(579,493),(656,372),720)
            self.flow.confirm.assert_called_once_with("佩佩",new,old[1],old)
            self.flow.inspect.assert_called_with(dst,"佩佩",gear=True)
            with self.assertRaisesRegex(ValueError,"禁止自动重试"):
                self.flow.equip(2,dst,"佩佩",new,old[1])
        self.assertEqual(self.flow.drag.call_count,2)

    def test_wrong_drop_no_second_drag(self):
        self.flow.inspect=Mock()
        self.flow.stable=Mock(return_value=(Mock(),Mock()))
        self.flow.frame=Mock(return_value=(Mock(),Mock()))
        self.flow.drag=Mock()
        with (patch("stronghold.live.placement.marker",side_effect=[(391,574),None,None,(391,574)]),
              patch("stronghold.live.placement.time.sleep"),
              patch("stronghold.live.placement.facing_prompt",return_value=False)):
            with self.assertRaisesRegex(ValueError,"落点"):
                self.flow.move(4,(4,2),"佩佩","右")
        self.assertEqual(self.flow.drag.call_count,1)


ARCHIVE=LOCAL_HISTORY/"单人18_小贾_20261226_0909"/"截图"

N19=LOCAL/"实战接管"/"20261227_032605_m1u3touk"/"记录"


@unittest.skipUnless((N19/"041627_653466100.jpg").is_file() and MAA_PACKAGES.is_dir() and MAA_MODELS.is_dir(),
                     "未安装单人19本机录像或 Maa OCR 资源")
class N19Replay(unittest.TestCase):
    def test_command_and_gear(self):
        from stronghold.live.maa_reader import MaaReader
        from stronghold.live.terrain_guard import preflight
        def frame(timecode):
            source=next(N19.glob(timecode+"_*.jpg"))
            return cv2.imdecode(np.fromfile(str(source),dtype=np.uint8),cv2.IMREAD_COLOR)
        with MaaReader(live=False) as reader:
            v=Vision(reader)
            pilot=Mock(reader=reader,map_profile={"map":"m06"},shop_warning=None)
            for stamp,screen in (("033153","bounty"),("033218","decision"),("035004","bounty")):
                self.assertEqual(v.scan(frame(stamp))["screen"],screen)
                with self.assertRaisesRegex(ValueError,"悬赏"):
                    preflight(pilot,frame(stamp))
            self.assertEqual(v.scan(frame("035055"),shop_only=True)["protocolSkill"],"lit")
            before=frame("035324")
            self.assertEqual(v.check_skill(before,9)["life"],6)
            with self.assertRaisesRegex(ValueError,"skill 9"):
                preflight(pilot,before)
            preflight(pilot,before,9)
            after=frame("035349")
            with self.assertRaisesRegex(ValueError,"指令可用"):
                v.check_skill(after,9)
            preflight(pilot,after)
            for drag in ([573,491,573,351,725],[664,493,577,351,718]):
                self.assertEqual(align_gear_drag(pilot,frame("041627"),drag)[2:4],[577,372])


def load(i):
    p=next(ARCHIVE.glob(f"{i:03}_*.jpg"))
    return cv2.imdecode(np.fromfile(str(p),dtype=np.uint8),cv2.IMREAD_COLOR)


@unittest.skipUnless(ARCHIVE.is_dir(),"未安装本机战绩")
class Replay(unittest.TestCase):
    def test_closed_camera(self):
        board=Board("m10")
        img=load(76)
        self.assertEqual(face(img,marker(img,board,(1,1))),"下")
        self.assertEqual(face(img,marker(img,board,(1,2))),"右")
        self.assertIsNotNone(marker(load(17),board,10))
        img=load(160)
        self.assertEqual(face(img,marker(img,board,(4,2))),"右")
        self.assertIsNone(marker(img,board,(4,1)))
        self.assertEqual(sum(marker(img,board,p) is not None for p in board.grid),8)

    @unittest.skipUnless(MAA_PACKAGES.is_dir() and MAA_MODELS.is_dir(),"没有本机 Maa OCR 资源")
    def test_real_modal_and_detail(self):
        from stronghold.live.maa_reader import MaaReader
        with MaaReader(live=False) as reader:
            f=Verified(Mock(reader=reader),Board("m10"))
            with self.assertRaises(ValueError):
                f.observe(load(158))
            f.observe(load(160))
            self.assertEqual(detail(reader,load(126)),("佩佩",("萨尔贡浓茶","虹彩活血饮料")))
            self.assertEqual(detail(reader,load(129)),("霍尔海雅",(None,None)))
            self.assertEqual(detail(reader,load(164)),("佩佩",("萨尔贡浓茶","瓶装烈性反应")))
            for i,new,old in ((159,"瓶装烈性反应","虹彩活血饮料"),(180,"不退者力场","瓶装烈性反应"),
                              (183,"不退者力场","瓶装烈性反应")):
                Verified(Mock(reader=reader),Board("m10")).observe(load(i),modal=True)
                dialog=gear_modal(reader,load(i))
                self.assertEqual(replace_point(dialog,"佩佩",new,old),(1026,550))
                with self.assertRaises(ValueError):
                    replace_point(dialog,"霍尔海雅",new,old)
            with self.assertRaises(ValueError):
                gear_modal(reader,load(160))
