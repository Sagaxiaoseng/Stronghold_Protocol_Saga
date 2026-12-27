"""单次授权和画面保护回归。全部使用替身，不连接窗口、不调用 runas。"""
from unittest.mock import patch
import unittest
import time

from stronghold.live import maa_session as m


class StubGame:
    pid = 1001
    version = "test"

    def __init__(self):
        self.sent = []
        self.alive = True
        self.frame = object()

    def check(self):
        if not self.alive:
            raise m.GameClosed("游戏已退出")

    def capture(self):
        self.check()
        return self.frame

    def send(self, action, frame, issued):
        self.sent.append(action)
        return [1.,2.]


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.game = StubGame()
        self.session = m.Session("test",self.game)

    def apply(self, key, op, **kw):
        req = dict(session="test",id=key,op=op,issued=time.perf_counter())
        req.update(kw)
        return self.session.dispatch(req)

    def test_start_is_single_and_not_implicit(self):
        import contextlib
        memory = bytearray(m.SLOT*2)
        def launch(sid,h,p):
            m._put(memory,0,dict(session=sid,state="ready",worker=1234))
        with patch.object(m,"_locked",lambda:contextlib.nullcontext(memory)), \
             patch.object(m,"_game",return_value=(123,1001)), \
             patch.object(m,"_elevate",side_effect=launch) as uac:
            with self.assertRaises(m.SessionError):
                m.command("resume")
            uac.assert_not_called()
            first = m.start()
            self.assertFalse(first["reused"])
            for state in ("ready","paused","ready"):
                m._put(memory,0,dict(first,state=state))
                self.assertTrue(m.start()["reused"])
                self.assertEqual(m.status()["worker"],1234)
            uac.assert_called_once()

    def test_decline_does_not_retry(self):
        import contextlib
        memory = bytearray(m.SLOT*2)
        with patch.object(m,"_locked",lambda:contextlib.nullcontext(memory)), \
             patch.object(m,"_game",return_value=(123,1001)), \
             patch.object(m,"_elevate",side_effect=m.SessionError("拒绝")) as uac:
            with self.assertRaises(m.SessionError):
                m.start()
            uac.assert_called_once()

    @patch.object(m,"_matches",return_value=True)
    @patch.object(m,"_stamp",return_value="abc")
    def test_pause_discards_and_resume_does_not_replay(self,*args):
        one = dict(action=[219,318],reference="abc")
        self.assertEqual(self.apply("1","input",**one)["times"],[1.,2.])
        self.assertIsNone(self.apply("1","input",**one))
        self.apply("2","pause")
        self.assertIn("error",self.apply("3","input",**one))
        self.apply("4","resume")
        self.assertIsNone(self.apply("3","input",**one))
        self.assertEqual(len(self.game.sent),1)
        self.apply("5","input",action=[500,451,651,110,550],reference="abc")
        self.assertEqual(len(self.game.sent),2)
        self.assertEqual(self.apply("6","stop")["state"],"stopped")
        self.assertIsNone(self.apply("7","input",**one))

    def test_expiry_invalid_and_foreign(self):
        self.assertIsNone(self.apply("id","input",session="expired"))
        self.assertIn("error",self.apply("x","input",action=[98,98],issued=time.perf_counter()-10))
        for i,bad in enumerate(([False,30],[-2,77],[50,80,1152,100,500],[88,90,100,23,8000],[1,2,3])):
            self.apply(f"ok{i}","resume")
            self.assertIn("error",self.apply(str(i),"input",action=bad))
        self.assertIn("error",self.apply("bad","unknown"))
        self.assertFalse(self.game.sent)

    def test_window_change_ends_session(self):
        self.game.alive = False
        self.assertEqual(self.apply("1","probe")["state"],"stopped")
        self.assertIsNone(self.apply("2","resume"))

    def test_mismatch_pauses_only(self):
        try:
            import numpy as np
        except ImportError:
            self.skipTest("图像保护检查需要 NumPy")
        self.game.frame = np.zeros((720,1152,3),dtype=np.uint8)
        action = [210,375,310,508,500]
        stamp = m._stamp(self.game.frame,action)
        self.assertTrue(m._matches(stamp,stamp))
        self.game.frame[484:532,286:334] = 250
        res = self.apply("1","input",action=action,reference=stamp)
        self.assertEqual(res["state"],"paused")
        self.assertTrue(res["error"])
        self.assertEqual(self.apply("2","probe")["size"],[1152,720])
        self.assertEqual(self.apply("3","resume")["state"],"ready")
        self.assertFalse(self.game.sent)


if __name__=="__main__":
    unittest.main()
