"""N20 冰面局的预览漏点与装备退场动画。测试只用替身，不连接游戏。"""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from stronghold.autonomous import scout
from stronghold.live import placement


class Preview(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.pilot=p=Mock(work=Path(tmp.name))
        self.state=dict(actualDifficulty=20,round=5,life=23,roster=[])
        self.view=dict(self.state,screen="shop",level=3,remaining=1,coins=2,frozen=False,
                       store=[dict(kind="operator",name="卡达",slot=i,score=.99) for i in range(1,6)])
        p.shop.scan.return_value=("shop",self.view)
        p.shop.freeze_state.return_value=False
        self.vision=Mock()
        self.vision.header.return_value=self.state.copy()
        self.vision.read_preview.return_value={"seen":["猎狗pro"]}
        def offset(frame):
            if frame=="panel":
                return 0
            raise ValueError("未见预览面板")
        self.vision.preview_offset.side_effect=offset
        for pm in (patch.object(scout.time,"sleep"),
                   patch.object(scout,"available",side_effect=lambda frame: frame!="missing"),
                   patch.object(scout,"_shop_visible",side_effect=lambda v,f,s: f=="shop"),
                   patch("stronghold.live.live_vision.Vision",return_value=self.vision),
                   patch("stronghold.live.review_resume.geometry",return_value=set())):
            pm.start()
            self.addCleanup(pm.stop)

    def run_preview(self,frames):
        self.pilot.reader.capture.side_effect=frames
        return scout.observe_preview(self.pilot,self.state,self.view)

    def test_miss_confirm_original_store_and_reopen_once(self):
        result=self.run_preview(["shop"]*8+["panel"]*2)
        self.assertTrue(result["openRetried"])
        self.assertEqual(result["seen"],["猎狗pro"])
        self.assertEqual(self.pilot.shop.scan.call_count,5)
        self.assertEqual([c.args for c in self.pilot.click.call_args_list],
                         [("shop",823,28),("shop",823,28),("panel",823,28)])

    def test_slow_open_and_second_miss(self):
        result=self.run_preview(["shop"]*6+["panel"]*2)
        self.assertFalse(result["openRetried"])
        self.assertEqual(self.pilot.click.call_count,2)
        self.pilot.click.reset_mock()
        with self.assertRaisesRegex(scout.Conflict,"补点一次"):
            self.run_preview(["shop"]*16)
        self.assertEqual(self.pilot.click.call_count,2)

    def test_partial_preview_or_transition_never_toggles_twice(self):
        for seen in ("panel","missing","overlay"):
            self.pilot.click.reset_mock()
            with self.assertRaises(scout.Conflict):
                self.run_preview(["shop"]*3+[seen]+["shop"]*4)
            self.pilot.click.assert_called_once()

    def test_final_shop_change_or_pause_cancels_retry(self):
        for changed in (dict(coins=1),dict(life=22),dict(round=6),dict(store=self.view["store"][:-1])):
            self.pilot.click.reset_mock()
            self.pilot.shop.scan.side_effect=[("shop",self.view)]*2+[("shop",dict(self.view,**changed))]
            with self.assertRaises(scout.Conflict):
                self.run_preview(["shop"]*8)
            self.pilot.click.assert_called_once()
        self.pilot.click.reset_mock()
        self.pilot.shop.scan.side_effect=None
        self.pilot.click.side_effect=lambda *args: (self.pilot.work/"plan.json").touch()
        with self.assertRaises(scout.Conflict):
            self.run_preview(["shop"]*8)
        self.pilot.click.assert_called_once()


class GearReceipt(unittest.TestCase):
    def setUp(self):
        self.m=placement.Verified(Mock(),Mock(key="m11"),header=(20,14,9))
        self.m.click=Mock()
        self.m.drag=Mock()
        self.m.frame=Mock(side_effect=[("f1","anim"),("f2","board"),("f3","board")])
        self.vision=Mock()
        self.vision.header.return_value=dict(actualDifficulty=20,round=14,life=9)
        self.vision.decision_overlay.return_value=None
        for pm in (patch.object(placement.time,"sleep"),
                   patch.object(placement,"facing_prompt",return_value=None),
                   patch.object(placement,"Vision",return_value=self.vision)):
            pm.start()
            self.addCleanup(pm.stop)

    @patch.object(placement,"in_detail",return_value=False)
    def test_panel_fade_waits_without_another_tap(self,_):
        self.m.observe=Mock(side_effect=[ValueError("画面未稳定"),None])
        self.assertEqual(self.m.dismiss("detail"),("f2","board"))
        self.m.click.assert_called_once()
        self.m.drag.assert_not_called()

    @patch.object(placement,"in_detail",return_value=False)
    def test_round_change_overlay_or_no_valid_header_cannot_be_retried(self,_):
        self.m.observe=Mock(side_effect=ValueError("画面未稳定"))
        for r,overlay,header in ((15,None,(20,14,9)),(14,"bounty",(20,14,9)),(14,None,())):
            self.m.header=header
            self.vision.header.return_value["round"]=r
            self.vision.decision_overlay.return_value=overlay
            self.m.frame.reset_mock()
            with self.assertRaises(ValueError):
                self.m.dismiss("detail")
            self.m.frame.assert_called_once()
        self.m.drag.assert_not_called()

    @patch.object(placement,"in_detail",return_value=True)
    @patch.object(placement,"detail")
    def test_unclear_name_requires_matching_owner_and_both_slots(self,detail,_):
        self.m.open_detail=Mock(return_value=("f","detail"))
        self.m.observe=Mock()
        self.m.dismiss=Mock()
        correct=("灵知",(None,None))
        for second in (correct, ("灵知",("谢拉格不融冰",None)), ("耶拉",(None,None))):
            detail.side_effect=[ValueError("详情姓名无法核实"),correct,second]
            self.m.frame=Mock(return_value=("f","detail"))
            if second==correct:
                self.assertEqual(self.m.inspect((5,1),"灵知",gear=True),correct[1])
            else:
                with self.assertRaises(ValueError):
                    self.m.inspect((5,1),"灵知",gear=True)
        self.m.dismiss.assert_called_once()
        self.m.drag.assert_not_called()
