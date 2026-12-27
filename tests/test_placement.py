"""用模拟会话和本机历史截图检查实名拖动，测试从不连接游戏窗口。"""
import unittest
from unittest.mock import Mock, patch

from stronghold.paths import LOCAL_HISTORY, MAA_MODELS, MAA_PACKAGES
from stronghold.core.board import Board
from stronghold.live.placement import (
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
