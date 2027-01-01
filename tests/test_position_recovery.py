"""验证原地未动与误落格的不同处理，不连接游戏。"""
import unittest
from unittest.mock import Mock,patch
from types import SimpleNamespace

from stronghold.live.placement import Verified
from stronghold.live.auto_place import can_start,check_view


class PositionRecovery(unittest.TestCase):
    def setUp(self):
        self.p=SimpleNamespace(reader=Mock(),shop=Mock())
        self.origin={1:(112,574)}
        self.placed={(3,2):(576,345)}
        self.m=Verified(self.p,SimpleNamespace(grid={(3,2):".",(2,2):"."},legal=lambda u,p:True),(20,9,12))
        self.m.frame=Mock(return_value=(None,self.origin))
        self.m.inspect=Mock()
        self.m.drag=Mock()
        for name,settings in [("marker",dict(side_effect=lambda img,b,p:img.get(p))),
                              ("facing_prompt",dict(return_value=False)),("face",dict(return_value="右")),
                              ("Vision.decision_overlay",dict(return_value=None)),("time.sleep",{})]:
            p=patch("stronghold.live.placement."+name,**settings)
            p.start()
            self.addCleanup(p.stop)

    def test_unmoved_reverify_source_and_retry_once(self):
        self.m.stable=Mock(side_effect=[(None,v) for v in [self.origin]*4+[self.placed]])
        result=self.m.move(1,(3,2),"仇白","右")
        self.assertTrue(result["recovered"])
        self.assertEqual(self.m.drag.call_count,2)
        self.assertEqual(self.m.inspect.call_count,3)

    def test_delayed_drag_wrong_tile_and_stuck(self):
        for images,n in [([self.origin,self.origin,self.placed],1),
                         ([self.origin,{1:(112,574),(2,2):(493,345)}],1),
                         ([self.origin]*5,2)]:
            self.m.stable=Mock(side_effect=[(None,v) for v in images])
            self.m.drag.reset_mock()
            with self.assertRaises(ValueError):
                self.m.move(1,(3,2),"仇白","右")
            self.assertEqual(self.m.drag.call_count,n)

    def test_tab_lag_only_rereads(self):
        s=dict(actualDifficulty=20,round=9,life=12,coins=4)
        self.p.shop.scan.side_effect=[(None,dict(s,screen="shop")),("ok",dict(s,screen="shopClosed"))]
        self.assertEqual(check_view(self.p,s,False),"ok")
        self.p.shop.scan.side_effect=[(None,dict(s,coins=3,screen="shop"))]
        with self.assertRaises(ValueError):
            check_view(self.p,s,False)

    def test_start_only_at_safe_verified_close(self):
        s=dict(round=11,coins=0)
        hint=dict(risk=["宽裕","宽裕"],flags=[])
        placed=dict(op="placed")
        self.assertTrue(can_start(s,hint,placed))
        for change in [dict(flags=["重构体"]),dict(risk=["临界"]),dict(unblocked=["上"]),
                       dict(reconstructions=[dict(status="verify")])]:
            self.assertFalse(can_start(s,dict(hint,**change),placed))
        self.assertFalse(can_start(s,hint,dict(op="review")))
        self.assertFalse(can_start(dict(s,coins=2),hint,placed))
        self.assertFalse(can_start(dict(s,round=15),hint,placed))
