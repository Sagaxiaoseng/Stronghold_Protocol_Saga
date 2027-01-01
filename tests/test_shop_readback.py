"""实机收店光标遮挡、小额余额与医疗阿米娅，全部离线。"""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from stronghold.core.board import Board
from stronghold.live.live_vision import Vision, shop_tab, shop_operator_alias
from stronghold.live.placement import Verified
from stronghold.paths import LOCAL, MAA_MODELS, MAA_PACKAGES


class ShopReadback(unittest.TestCase):
    def test_currency_requires_two_matching_local_reads_and_digit_width(self):
        for raw,width,first,second,expected in [
            ("12",5,"1","1",1), ("12",5,"1","12",None), ("12",16,"","",12),
            ("19",0,"1","1",None), ("11",5,"1","1",1),
            ("10",5,"1","1",1), ("",5,"1","1",1), ("10",17,"10","10",10),
            ("1",17,"10","10",10), ("10",5,"1","10",None), ("1",5,"10","10",None),
            ("10",17,"1","1",None), ("1",0,"1","1",None), ("1",28,"1","1",None),
            ("1",5,"1","",None), ("0",11,"","",0), ("11",12,"","",11)
        ]:
            with self.subTest(raw=raw,width=width,first=first,second=second):
                im=np.zeros((720,1152,3),np.uint8)
                im[558:571,1074:1074+width]=150
                v=Vision(Mock())
                v.text=Mock(side_effect=[(raw,.99),(first,.99),(second,.99)])
                self.assertEqual(v.coins(im),expected)

    def test_occluded_tab_requires_independent_closed_layout(self):
        im=np.zeros((720,1152,3),np.uint8)
        im[671:689,1054:1069]=200
        v=Vision(Mock())
        v.decision_overlay=Mock(return_value=None)
        for first,closed,opened,ready,expected in [
            ("展","剩余可放置角色：0","","准备就绪","展开"),
            ("展","剩余可放置角色：8","","准备就绪","展开"),
            ("展","剩余可放置角色：3","剩余可放置角色：2","准备就绪",""),
            ("收","剩余可放置角色：1","","准备就绪",""),
            ("展","刷新","","准备就绪",""),
            ("展","剩余可放置角色：9","","准备就绪",""),
            ("展","剩余可放置角色：4","","",""),
        ]:
            with self.subTest(first=first,closed=closed,opened=opened,ready=ready):
                v.text=Mock(side_effect=[(s,.99) for s in (first,closed,opened,ready)])
                self.assertEqual(shop_tab(v,im,"展"),expected)
        v.decision_overlay.return_value="bounty"
        self.assertEqual(shop_tab(v,im,"展"),"")

    def test_amiya_only_when_the_name_resolves_unambiguously(self):
        self.assertEqual(shop_operator_alias("阿米娅",.96,"阿米娅",.99),"阿米娅（医疗）")
        self.assertIsNone(shop_operator_alias("阿米娅",.81,"阿米娅",.99))
        self.assertIsNone(shop_operator_alias("阿米娅",.99,"阿米亚",.99))
        with patch("stronghold.live.live_vision.OPS",{"阿米娅（医疗）":{},"阿米娅（近卫）":{}}):
            self.assertIsNone(shop_operator_alias("阿米娅",.99,"阿米娅",.99))


ARCHIVE=LOCAL/"实战接管"/"20261228_032408_e_qj_4pj"/"记录"


@unittest.skipUnless(ARCHIVE.is_dir() and MAA_MODELS.is_dir() and MAA_PACKAGES.is_dir(),
                     "未安装本机 N20 录像或 Maa OCR 资源")
class ReadbackReplay(unittest.TestCase):
    def test_frozen_ice_does_not_hide_last_card(self):
        from stronghold.live.maa_reader import MaaReader
        from stronghold.live.live import load_image
        from stronghold.live.roll_runner import RollSession,refine
        path=ARCHIVE/"034505_929667600.jpg"
        if not path.is_file():
            self.skipTest("未保存该冻结后的图片")
        with MaaReader(live=False) as reader:
            img=load_image(path)
            data=Vision(reader).scan(img,shop_only=True)
            refine(reader,img,data)
            self.assertEqual(data["issues"],[])
            self.assertEqual([c.get("name") for c in data["store"]],
                             ["蜂鸣器","仇白","忍冬","忍冬","霜叶","青枳"])
            self.assertIs(RollSession.freeze_state(SimpleNamespace(reader=reader),img),True)

    def test_challenge_frames(self):
        from stronghold.live.maa_reader import MaaReader
        from stronghold.live.live import load_image
        with MaaReader(live=False) as reader:
            v=Vision(reader)
            for stamp,gold,r in [
                ("032629",10,1),("032726",4,1),("032755",4,1),
                ("033158",1,2),("033203",1,2),("033222",0,2),("035445",1,9),
                ("040103",14,10),("040107",14,10),("041329",13,12),("041924",1,13),
            ]:
                with self.subTest(stamp=stamp):
                    path=next(ARCHIVE.glob(stamp+"_*.jpg"),None)
                    if path is None:
                        self.skipTest("该实机帧已清理")
                    im=load_image(path)
                    o=v.scan(im,shop_only=True)
                    self.assertEqual((o["round"],o["coins"],o["issues"]),(r,gold,[]))
                    if stamp in ("032726","032755","033222","040103","040107"):
                        self.assertEqual(o["screen"],"shopClosed")
                        Verified(SimpleNamespace(reader=reader),Board("m04")).observe(im)
                    else:
                        self.assertEqual(o["screen"],"shop")
                    if stamp=="041329":
                        self.assertEqual(o["store"][3]["name"],"阿米娅（医疗）")
