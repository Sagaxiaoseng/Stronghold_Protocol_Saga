"""N20 残留卡面、确认弹窗和购买回执。只用合成图与模拟时钟。"""
import tempfile
import unittest
from unittest.mock import Mock,patch

import numpy as np

from stronghold.live.live_vision import Vision
from stronghold.live.roll_runner import RollSession,purchase_button,refresh_receipt


class Readbacks(unittest.TestCase):
    def test_paid_free_and_unstable_refresh(self):
        before=dict(screen="shop",store=["余","夕"],coins=3,round=10,level=5,life=12,
                    actualDifficulty=20,remaining=0)
        charged=dict(before,coins=2)
        after=dict(charged,store=["风絮","余"])
        free=dict(after,coins=3)
        for a,b,c,expected in [(before,before,2,"unchanged"),(charged,charged,2,"charged"),
                               (after,after,2,"verified"),(free,free,3,"verified"),
                               (before,before,3,"uncertain"),(after,charged,2,"uncertain"),
                               (after,dict(after,issues=["遮挡"]),2,"uncertain"),
                               (after,dict(after,remaining=1),2,"uncertain")]:
            self.assertEqual(refresh_receipt(before,(a,b),c),expected)

    @patch("stronghold.live.roll_runner.time.sleep")
    def test_no_second_click_without_prompt(self,_):
        with tempfile.TemporaryDirectory() as folder:
            reader,act=Mock(),Mock()
            reader.capture.return_value=np.zeros((720,1152,3),np.uint8)
            session=RollSession(reader,act,lambda:True,folder,confirm_purchase=purchase_button)
            reader.line.side_effect=[("确认购买",.6),("确认",1.),("余",1.)]
            self.assertIsNone(session.select_purchase(520))
            act.assert_not_called()
            reader.line.side_effect=[("",0),("确认购买",.99)]
            self.assertIsNotNone(session.select_purchase(520))

    @patch("stronghold.live.roll_runner.time.sleep")
    def test_late_lock_confirmation_never_toggles_twice(self,_):
        with tempfile.TemporaryDirectory() as folder:
            act=Mock()
            session=RollSession(Mock(),act,lambda:True,folder)
            session.key="R07_test"
            session.freeze_state=Mock(side_effect=[False,False,False,True,True])
            obs=dict(screen="shop",store=["仇白"],round=7,coins=0)
            session.scan=Mock(return_value=(None,obs))
            reply=session.freeze(None,None,obs,dict(name="仇白",op="freeze"),settle=True)
            self.assertTrue(reply["verified"])
            act.assert_called_once()

    def test_only_read_overlays_with_confident_text(self):
        frame=np.zeros((720,1152,3),np.uint8)
        frame[438:480,620:760,2]=180
        v=Vision(Mock())
        v.text=Mock(side_effect=[("确认准备吗",.99),("剩余资金将在离开休整期时清空",.99)])
        self.assertEqual(v.decision_overlay(frame),"unspent")
        v.text=Mock(return_value=("确认准备吗",.40))
        self.assertIsNone(v.decision_overlay(frame))
        frame[438:480,620:760]=0
        frame[22:64,145:280]=(255,210,0)
        v.text=Mock(return_value=("机密商店",.98))
        self.assertEqual(v.decision_overlay(frame),"secretShop")
