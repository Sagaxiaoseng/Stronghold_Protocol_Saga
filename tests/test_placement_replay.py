"""只使用合成画面和本地历史帧，绝不连接游戏。"""
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

from stronghold.core.board import Board
from stronghold.live._cv import cv2
from stronghold.live.auto_place import preflight_frame
from stronghold.live.placement import (
    Verified, cancel_point, drop_point, face, facing_prompt, marker, near,
)
from stronghold.paths import LOCAL, MAA_MODELS, MAA_PACKAGES


class Direction(unittest.TestCase):
    def setUp(self):
        delay=patch("stronghold.live.placement.time.sleep")
        delay.start()
        self.addCleanup(delay.stop)
        self.board=Board("m04")
        self.m=Verified(SimpleNamespace(reader=Mock()),self.board,(20,1,23))
        self.m.drag=Mock()
        self.m.click=Mock()
        self.m.inspect=Mock()
        self.m.frame=Mock()
        self.m.stable=Mock()
        self.blank=np.zeros((720,1152,3),np.uint8)
        header=patch("stronghold.live.placement.Vision.header",
                     return_value=dict(round=1,life=23,actualDifficulty=20))
        self.header=header.start()
        self.addCleanup(header.stop)

    def diamond(self,y=372):
        img=self.blank.copy()
        corners=np.array([[576,y-165],[773,y-17],[576,y+165],[378,y-17]],np.int32)
        cv2.polylines(img,[corners],True,(255,255,255),2)
        return img

    def test_both_opencv_shapes_and_negative_cases(self):
        img=self.diamond()
        segments=np.array([[576,207,773,355],[773,355,576,537],
                           [576,537,378,355],[378,355,576,207]],np.int32)
        for lines in (segments,segments[:,None,:]):
            with patch.object(cv2,"HoughLinesP",return_value=lines):
                self.assertTrue(near(facing_prompt(img),(576,372),2))
                self.assertFalse(facing_prompt(self.blank))
        for lines in (None,segments[:0],segments[:2]):
            with patch.object(cv2,"HoughLinesP",return_value=lines):
                self.assertFalse(facing_prompt(img))

    def test_foot_is_distinct_from_name_tap(self):
        self.assertEqual(drop_point(self.board,(3,2)),(576,372))
        self.assertEqual(drop_point(self.board,(4,3)),(653,305))
        self.assertEqual(drop_point(Board("m06"),(3,3)),(576,288))

    def test_same_destination_for_deploy_move_replace_swap(self):
        for src in (10,(3,3)):
            for other in (None,"霜叶"):
                with self.subTest(src=src,other=other):
                    self.m.drag.reset_mock()
                    self.m.stable.return_value=(None,self.blank)
                    self.m.frame.return_value=(None,self.blank)
                    old=(949,574) if src==10 else (577,278)
                    dest=(577,345)
                    with patch("stronghold.live.placement.marker",
                               side_effect=[old,dest if other else None,dest,old if other else None]),patch(
                                   "stronghold.live.placement.face",return_value="右"):
                        self.m.move(src,(3,2),"拉普兰德","右",other)
                    self.m.drag.assert_called_once_with(None,old,(576,372),615)

    def test_delayed_direction_before_swipe(self):
        target=self.diamond()
        self.m.stable.return_value=(None,self.blank)
        self.m.frame.side_effect=[(None,img) for img in (self.blank,target,self.blank)]
        with patch("stronghold.live.placement.marker",
                   side_effect=[(949,574),None,(576,345),None]),patch(
                       "stronghold.live.placement.face",return_value="右"):
            result=self.m.move(10,(3,2),"拉普兰德","右")
        self.assertTrue(result["verified"])
        self.assertEqual(self.m.drag.call_count,2)
        self.assertEqual(self.m.drag.call_args_list[0].args[2],(576,372))
        self.assertTrue(near(self.m.drag.call_args_list[1].args[1],(576,372),4))

    def test_direction_retry_only_on_same_prompt(self):
        target=self.diamond()
        pt=facing_prompt(target)
        for frames,count,ok in [([target,self.blank],1,True),
                                ([target,target,self.blank],2,True),
                                ([target,target,target],2,False),
                                ([target,self.diamond(299)],1,False)]:
            self.m.frame.side_effect=[(None,img) for img in frames]
            self.m.drag.reset_mock()
            def attempt():
                return self.m.select_direction(None,target,pt,(576,372),"拉普兰德","右")
            if ok:
                self.assertTrue(attempt())
            else:
                with self.assertRaises(ValueError):
                    attempt()
            self.assertEqual(self.m.drag.call_count,count)
            self.m.click.assert_not_called()

    def test_wrong_preview_no_blind_cancellation(self):
        wrong=self.diamond(299)
        self.m.pilot.reader.line.return_value=("拉普兰德",1.)
        with self.assertRaisesRegex(ValueError,"取消按钮"):
            self.m.select_direction(None,wrong,facing_prompt(wrong),(576,372),"拉普兰德","右")
        self.m.click.assert_not_called()
        self.m.drag.assert_not_called()

    def test_no_cancel_after_round_change(self):
        wrong=self.diamond(299)
        self.m.frame.return_value=(None,wrong)
        self.header.side_effect=[dict(round=r,life=23,actualDifficulty=20) for r in (1,2)]
        with patch("stronghold.live.placement.cancel_point",return_value=(447,176)):
            with self.assertRaisesRegex(ValueError,"回合信息变化"):
                self.m.select_direction(None,wrong,facing_prompt(wrong),(576,372),"拉普兰德","右")
        self.m.click.assert_not_called()
        self.m.drag.assert_not_called()

    def test_wrong_preview_cancel_then_retry_once(self):
        wrong=self.diamond(299)
        self.m.stable.return_value=(None,self.blank)
        self.m.frame.return_value=(None,wrong)
        self.m.unchanged_move=Mock(return_value=True)
        with patch("stronghold.live.placement.marker",
                   side_effect=[(949,574),None]*2),patch(
                       "stronghold.live.placement.cancel_point",return_value=(447,176)):
            with self.assertRaisesRegex(ValueError,"已取消"):
                self.m.move(10,(3,2),"拉普兰德","右")
        self.assertEqual(self.m.drag.call_count,2)
        self.assertEqual(self.m.click.call_count,2)
        self.m.unchanged_move.assert_called_once()
        self.assertEqual(self.m.inspect.call_count,2)


SESSION=LOCAL/"实战接管"/"20261228_111249_2m1r1cks"
ARCHIVE=SESSION/"记录"


def frame(stamp):
    path=next(ARCHIVE.glob(stamp+"*.jpg"))
    return cv2.imdecode(np.fromfile(str(path),dtype=np.uint8),cv2.IMREAD_COLOR)


@unittest.skipUnless((ARCHIVE/"111608_635896100.jpg").is_file()
                     and (ARCHIVE/"111626_567150900.jpg").is_file(),"缺少本机 R1 预览和实落帧")
class N20Replay(unittest.TestCase):
    def test_r1_preview_and_actual_tile(self):
        board=Board("m04")
        preview=facing_prompt(frame("111608"))
        self.assertTrue(near(preview,drop_point(board,(3,3)),10))
        self.assertFalse(near(preview,drop_point(board,(3,2)),22))
        actual=frame("111626")
        self.assertFalse(facing_prompt(actual))
        self.assertIsNone(marker(actual,board,(3,2)))
        self.assertEqual(face(actual,marker(actual,board,(3,3))),"右")

    @unittest.skipUnless(MAA_PACKAGES.is_dir() and MAA_MODELS.is_dir(),"缺少本机离线 OCR 资源")
    def test_cancel_and_round_boundaries(self):
        from stronghold.live.maa_reader import MaaReader
        with MaaReader(live=False) as reader:
            img=frame("111608")
            point=facing_prompt(img)
            self.assertTrue(near(cancel_point(reader,img,point,"拉普兰德"),(447,176),5))
            with self.assertRaises(ValueError):
                cancel_point(reader,img,point,"霜叶")
            if not (SESSION/"逐轮阵容.json").is_file():
                self.skipTest("缺少各回合对应阵容")
            roster=json.loads((SESSION/"逐轮阵容.json").read_text(encoding="utf-8-sig"))
            for r,stamp in enumerate(("111701","111845","112051","112300","112704",
                                      "112953","113310","113725","114021","114347",
                                      "114827","115218","115520","120035","120643"),1):
                if not any(ARCHIVE.glob(stamp+"*.jpg")):
                    self.skipTest("缺少本机回合结束帧")
                state=roster[str(r)]
                img=frame(stamp)
                if r in (6,12):
                    # 两张都是展开商店的俯视图，不能套用收店后的拖放坐标。
                    with self.assertRaisesRegex(ValueError,"备战视角"):
                        preflight_frame(state,img,reader)
                    continue
                result=preflight_frame(state,img,reader)
                self.assertEqual(result["occupied"],len(state["roster"]))
                for u in state["roster"]:
                    if u.get("pos"):
                        self.assertIn(result["facing"][u["uid"]],(u["facing"],None))
