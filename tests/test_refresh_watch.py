"""刷新观察器只读回放。使用同一份商店图模拟重复帧，不产生游戏输入。"""
from stronghold.paths import LOCAL, LOCAL_HISTORY
import copy
import unittest

FOLDER = LOCAL_HISTORY/"个人15_第2轮_五次刷新"


class FakeTime:
    def __init__(self, images):
        self.images = images
        self.t = 1.
        self.count = 0

    def capture(self):
        self.t += .036
        self.count += 1
        return self.images[min(self.count,len(self.images))-1]

    def sleep(self, seconds):
        self.t += seconds

    def now(self):
        return self.t


@unittest.skipUnless((FOLDER/"第5刷.png").is_file(),"本机私有商店截图未安装")
class Watch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from stronghold.live.live import load_image
        from stronghold.live.maa_reader import MaaReader
        from stronghold.live.live_vision import Gallery, Vision
        from stronghold.live import refresh_watch
        cls.module = refresh_watch
        cls.frames = [load_image(FOLDER/name) for name in
                      ["刷新前.png"]+[f"第{i}刷.png" for i in range(1,6)]]
        reader = MaaReader(False)
        reader.__enter__()
        cls.addClassCleanup(reader.close)
        cls.vision = Vision(reader,{"map":"m06"},Gallery(LOCAL/"外观.npz"))
        cls.old = [cls.vision.scan(frame) for frame in cls.frames]

    def observe(self, i, sequence, scan=None, timeout=1.):
        timer = FakeTime(sequence)
        def read(frame):
            timer.t += .070
            return (scan or self.vision.scan)(frame)
        return self.module.wait_refresh(timer.capture,read,self.frames[i],self.old[i],
                   timeout=timeout,clock=timer.now,pause=timer.sleep,click_times=(.93,.99))

    def test_five_changes(self):
        for i in range(5):
            with self.subTest(refresh=i+1):
                before,after = self.frames[i:i+2]
                final,obs,trace = self.observe(i,[before,after,after])
                self.assertIs(final,after)
                self.assertEqual(len(trace["polls"]),3)
                self.assertEqual(trace["polls"][-1]["state"],"accepted")
                self.assertEqual(obs["coins"],4-i)
                self.assertEqual(obs["store"],self.old[i+1]["store"])
                self.assertAlmostEqual(trace["clickMs"],60)
                self.assertAlmostEqual(trace["clickToResultMs"],trace["observeMs"]+70)

    def test_wrong_balance_and_missing_names(self):
        bad = copy.deepcopy(self.old[1])
        bad["store"][1]["name"]=None
        queue = iter([dict(self.old[1],coins=5),bad,self.old[1]])
        _,_,trace = self.observe(0,[self.frames[1]],scan=lambda im:next(queue))
        self.assertEqual([r["state"] for r in trace["polls"] if "readMs" in r],
                         ["wrong_balance","incomplete_cards","accepted"])

    def test_session_refresh_once_without_real_input(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from time import perf_counter
        from stronghold.live.live import watch_once
        profile = {"map":"m06","types":["飞行","复苏"]}
        args = SimpleNamespace(trace=None,session_refresh=True,watch_refresh=2,budget_ms=0)
        fake = FakeTime([self.frames[3],self.frames[3],self.frames[4]])
        reader = SimpleNamespace(capture=fake.capture,line=self.vision.reader.line)
        with patch("stronghold.live.maa_session.click",return_value={"times":[perf_counter(),perf_counter()]}) as sent:
            obj,_,_ = watch_once(reader,self.vision,profile,args)
            sent.assert_called_once()
            self.assertEqual(sent.call_args.args[1:],(1096,508))
            self.assertEqual(obj["observation"]["coins"],1)
            self.assertTrue(obj["refresh"]["clickToResultMs"]>0)

    def test_session_blocks_zero_balance_or_changed_shop(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from stronghold.live.live import watch_once
        args = SimpleNamespace(trace=None,session_refresh=True,watch_refresh=2,budget_ms=0)
        for pair in ((5,5),(3,4)):
            fake = FakeTime([self.frames[i] for i in pair])
            reader = SimpleNamespace(capture=fake.capture,line=self.vision.reader.line)
            with patch("stronghold.live.maa_session.click") as sent:
                with self.assertRaises(ValueError):
                    watch_once(reader,self.vision,{},args)
                sent.assert_not_called()

    def test_idle_or_transient(self):
        images = [self.frames[0],self.frames[1],self.frames[0]]
        with self.assertRaises(self.module.RefreshTimeout) as caught:
            self.observe(0,images,lambda im:self.fail("单帧变化不应触发识别"),timeout=.3)
        self.assertTrue(caught.exception.trace["polls"])

    def test_refuse_unsafe_readings(self):
        with self.assertRaises(ValueError):
            self.module.baseline(self.old[5])
        for change in [dict(round=3),dict(screen="battle"),dict(level=2),dict(remaining=4)]:
            self.assertTrue(self.module.reject_reason(self.old[0],dict(self.old[1],**change)))
        self.assertTrue(self.module.reject_reason(self.old[0],dict(self.old[0],coins=4)))


if __name__ == "__main__":
    unittest.main()
