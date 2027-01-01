"""只读 watch 的回归测试。使用模拟时钟与离线帧，不连接游戏进程。"""
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

from stronghold.live.watch import watch


class WatchTest(unittest.TestCase):
    def setUp(self):
        self.now = 0.
        clock = patch("stronghold.live.watch.time")
        self.addCleanup(clock.stop)
        t = clock.start()
        t.monotonic.side_effect = lambda: self.now
        t.sleep.side_effect = self.advance
        t.time_ns.return_value = 123
        self.frame = np.zeros((720, 1152, 3), dtype=np.uint8)
        # 有意不提供任何输入、激活前台或截图以外的控制方法。
        self.pilot = SimpleNamespace(
            shop=SimpleNamespace(scan=Mock()),
            reader=SimpleNamespace(line=Mock(return_value=("", 0.))),
        )

    def advance(self, seconds):
        self.now += seconds

    def feed(self, *observations):
        self.pilot.shop.scan.side_effect = [(self.frame, obs) for obs in observations]

    def test_requires_consecutive_next_shop_frames(self):
        old = dict(screen="shop", round=4, coins=0)
        new = dict(screen="shop", round=5, coins=9, store=[dict(name="余"), dict(kind="empty")])
        self.feed(old, old, dict(screen="battle", round=4), new,
                  dict(actualDifficulty=20), new, dict(new, coins=10), new, new)
        report = watch(self.pilot, 4)
        self.assertEqual(report["round"], 5)
        self.assertEqual(report["store"], ["余", "-"])
        self.assertEqual(report["seconds"], 8)
        self.assertEqual(report["scans"], 9)
        json.dumps(report)

    def test_first_loss_has_bounded_evidence(self):
        end = dict(screen="shop", round=6, coins=9)
        self.feed(*(dict(screen="battle", round=5, life=n)
                    for n in [16]*24 + [13, 12, 11]), end, end)
        with tempfile.TemporaryDirectory() as tmp:
            self.pilot.records = Path(tmp)
            result = watch(self.pilot, 5)
            self.assertEqual(set(result["photos"]), {"first", "mid", "before_loss", "loss", "last"})
            self.assertEqual(len(list(Path(tmp).glob("*.jpg"))), 5)

    def test_ready_failed_returns_without_another_click(self):
        old=dict(screen="shop",round=11,actualDifficulty=20,coins=0,level=5,life=12)
        self.feed(*([old]*6))
        report=watch(self.pilot,11)
        self.assertEqual((report["screen"],report["seconds"]),("review",4))
        # 已看见真实战斗就不再把短暂残影判为漏点。
        self.feed(dict(screen="battle",round=11),*([old]*5),dict(screen="bounty"),dict(screen="bounty"))
        self.assertEqual(watch(self.pilot,11)["screen"],"bounty")

    def test_shop_overlays_report_before_timeout(self):
        for screen in ("unspent","secretShop"):
            self.feed(dict(screen=screen),dict(screen=screen))
            self.assertEqual(watch(self.pilot,10)["screen"],screen)

    def test_headerless_bounty_and_closed_shop(self):
        for candidate in [dict(screen="decision"), dict(screen="bounty", round=None),
                          dict(screen="shopClosed", round=3)]:
            self.feed(dict(screen="battle", round=2), candidate, candidate)
            report = watch(self.pilot, 2)
            self.assertEqual(report["screen"], candidate["screen"])
            self.assertEqual(report["scans"], 3)

    def test_tactical_decision_blocks_shop_and_skill(self):
        from stronghold.live.live_vision import Vision
        self.frame[22:64, 145:280] = (255, 210, 0)
        self.pilot.reader.line.return_value = ("战术决策", .95)
        vision = Vision(self.pilot.reader)
        entry = vision.scan(self.frame, shop_only=True)
        self.assertEqual(entry["screen"], "decision")
        self.assertEqual(entry["protocolSkill"], "blocked")
        with self.assertRaisesRegex(ValueError, "决策"):
            vision.check_skill(self.frame, 11)
        self.feed(entry, entry)
        self.assertEqual(watch(self.pilot, 10)["screen"], "decision")

    def test_boss_and_result_photos(self):
        boss = dict(actualDifficulty=20, round=None, life=None)
        self.feed(boss, boss, {}, {}, {}, {})
        title = ("模拟完成", .98)
        evidence = [title, ("返回主页", .99), ("15", .99)]
        self.pilot.reader.line.side_effect = [
            ("0/22", .97), ("22/22", .99), ("", 0.), title, ("", .1), *evidence, *evidence,
        ]
        with tempfile.TemporaryDirectory() as tmp:
            self.pilot.records = Path(tmp)
            report = watch(self.pilot, 15)
            self.assertEqual(report["screen"], "result")
            self.assertEqual(report["outcome"], "模拟完成")
            self.assertEqual(report["passed"], 15)
            self.assertEqual(report["scans"], 6)
            self.assertEqual(set(report["photos"]), {"first", "last", "result"})
            for image in report["photos"].values():
                self.assertTrue((Path(tmp) / image).is_file())

    def test_result_does_not_imply_fifteen_rounds(self):
        self.feed({}, {})
        self.pilot.reader.line.side_effect = [("模拟完成", .99), ("返回主页", .98), ("14", .98)] * 2
        self.assertEqual(watch(self.pilot, 15)["passed"], 14)
        self.feed({}, {})
        self.pilot.reader.line.side_effect = [("模拟中断", 1), ("返回主页", 1), ("?", .2)] * 2
        report = watch(self.pilot, 4)
        self.assertEqual(report["outcome"], "模拟中断")
        self.assertNotIn("passed", report)
        self.feed({}, {})
        self.pilot.reader.line.side_effect = [("模拟中断",1), ("返回主页",1), ("10",.99)] * 2
        self.assertEqual(watch(self.pilot,11)["passed"],10)

    def test_timeout_read_error_and_invalid_arguments(self):
        self.pilot.shop.scan.return_value = (self.frame, {})
        report = watch(self.pilot, 8, 2.5)
        self.assertEqual(report, dict(screen="timeout", watchedRound=8, scans=3, seconds=2.5))
        self.pilot.shop.scan.side_effect = RuntimeError("窗口已变更")
        self.assertEqual(watch(self.pilot, 1)["screen"], "review")
        for args in ((1, 0), (0, 1), (16, 10), (1, float("nan")), (True, 5)):
            with self.assertRaises(ValueError):
                watch(self.pilot, *args)
