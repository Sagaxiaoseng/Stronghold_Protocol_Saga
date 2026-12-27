"""通用接管入口。使用内存中的 Maa 会话与历史截图，不启动游戏或请求 UAC。"""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from stronghold.live import maa_session as maa, pilot
from stronghold.market.roll_policy import prepare, confirmed
from stronghold.paths import LOCAL_HISTORY, ROOT
from tests.test_maa_session import StubGame


class PilotTests(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.stdout = stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self.mem = bytearray(maa.SLOT * 2)
        self.game = StubGame()
        self.reader = Mock(hwnd=34)
        self.reader.capture.return_value = self.game.frame
        self.fg = stack.enter_context(patch.object(maa, "foreground", return_value=True))
        stack.enter_context(patch.object(maa, "_game", return_value=(34, self.game.pid)))
        stack.enter_context(patch.object(maa, "_locked", lambda: contextlib.nullcontext(self.mem)))
        self.uac = stack.enter_context(patch.object(maa, "_elevate", side_effect=self.launch))
        stack.enter_context(patch.object(maa, "_wait", side_effect=self.wait))
        stack.enter_context(patch.object(maa, "_matches", return_value=True))
        stack.enter_context(patch.object(maa, "_stamp", return_value="frame"))
        clock = stack.enter_context(patch.object(pilot, "time", wraps=pilot.time))
        clock.sleep = Mock()

    def launch(self, sid, hwnd, pid):
        self.owner = maa._get(self.mem, 0)["panel"]
        self.worker = maa.Session(sid, self.game)
        maa._put(self.mem, 0, self.worker.info())

    def wait(self, mem, check, seconds, failure):
        req = maa._get(mem, 1)
        if req:
            maa._put(mem, 1, {})
            maa._put(mem, 0, self.worker.dispatch(req))
        info = maa._get(mem, 0)
        self.assertTrue(check(info), failure)
        return info

    def make(self, info):
        return pilot.Pilot(self.reader, info, self.root, False)

    def test_one_owner_multiple_games_and_commands(self):
        with pilot.connection() as info:
            app = self.make(info)
            first = app.work
            app.snapshot = Mock()
            app.run(io.StringIO("authorize\nlook\npause\n100 200; 50 50\nresume\n"
                                "new\n200 300; 50 60 70 80; 50 60 70 80 300\nquit\n"))
            self.assertEqual(self.owner, os.getpid())
            self.assertNotEqual(first, app.work)
            self.assertTrue((first / "记录/start.jsonl").is_file())
            self.assertTrue((app.work / "记录/start.jsonl").is_file())
            self.assertEqual(self.game.sent, [[200,300], [50,60,70,80,550], [50,60,70,80,300]])
            self.assertEqual(maa.status()["state"], "ready")
        self.assertEqual(maa.status()["state"], "stopped")
        self.uac.assert_called_once()

    def test_reuse_preserves_paused_and_does_not_close_owner(self):
        old = maa.start()
        maa.command("pause")
        for attach in (False, True):
            with pilot.connection(attach) as info:
                self.assertTrue(info["reused"])
                self.assertEqual(info["session"], old["session"])
                self.assertEqual(info["state"], "paused")
        self.assertEqual(maa.status()["state"], "paused")
        self.uac.assert_called_once()

    def test_attach_without_owner_and_denied_authorization(self):
        with self.assertRaises(maa.SessionError), pilot.connection(True):
            self.fail("没有会话")
        self.uac.assert_not_called()
        self.uac.side_effect = maa.SessionError("拒绝")
        with self.assertRaisesRegex(maa.SessionError, "拒绝"), pilot.connection():
            self.fail("授权被拒绝")
        self.uac.assert_called_once()

    def test_stop_on_error_and_eof(self):
        for fail in (False, True):
            self.mem[:] = bytes(len(self.mem))
            expected = self.assertRaisesRegex(RuntimeError, "截图失败") if fail else contextlib.nullcontext()
            with expected, pilot.connection() as info:
                app = self.make(info)
                app.snapshot = Mock(side_effect=RuntimeError("截图失败") if fail else None)
                app.run(io.StringIO(""))
            self.assertEqual(maa.status()["state"], "stopped")

    def test_foreground_and_invalid_action(self):
        with pilot.connection() as info:
            app = self.make(info)
            self.fg.return_value = False
            with self.assertRaises(maa.SessionError):
                app.action("250 200")
            self.fg.return_value = True
            with self.assertRaises(maa.SessionError):
                app.action("250 200 0 50")
            self.assertFalse(self.game.sent)

    def test_raw_equipment_breaks_following_inputs_until_snapshot(self):
        import numpy as np
        self.reader.capture.return_value=np.zeros((720,1152,3),np.uint8)
        with pilot.connection() as info, patch("stronghold.live.placement.align_gear_drag",
                                               return_value=[573,491,577,372,725]) as align:
            app = self.make(info)
            app.run(io.StringIO("573 491 573 351 725;w1;664 493 577 351 718;1070 92\n200 300\nquit\n"))
            self.assertEqual(self.game.sent,[[573,491,577,372,725],[200,300]])
            align.assert_called_once()
            self.assertIn("坐标穿戴未核实持有者",self.stdout.getvalue())

    def test_two_skill_checks_cover_manual_coordinates_and_named_command(self):
        with pilot.connection() as info, patch("stronghold.live.live_vision.Vision.check_skill") as check:
            app = self.make(info)
            header={"round":9,"life":6,"actualDifficulty":19}
            for token in ("1108 186","skill 9"):
                with self.subTest(token=token):
                    check.side_effect=[header,ValueError("悬赏")]
                    with self.assertRaisesRegex(ValueError,"悬赏"):
                        app.action(token)
                    check.side_effect=[header,dict(header,round=10)]
                    with self.assertRaisesRegex(ValueError,"局面已变化"):
                        app.action(token)
            self.assertFalse(self.game.sent)
            check.side_effect=[header,header]
            app.action("skill 9")
            self.assertEqual(self.game.sent,[[1111,189]])
            self.assertEqual(check.call_args.args[1],9)

    def test_replacement_does_not_receive_input_or_cleanup(self):
        with pilot.connection() as info:
            app = self.make(info)
            maa._put(self.mem, 0, dict(session="replacement", state="starting", panel=0))
            self.launch("replacement", 34, self.game.pid)
            with self.assertRaises(maa.SessionError):
                app.click(self.game.frame, 250, 200)
            with self.assertRaises(maa.SessionError):
                app.action("pause")
        self.assertFalse(self.game.sent)
        self.assertEqual(maa.status()["state"], "ready")
        self.assertEqual(maa.status()["session"], "replacement")

    def test_roll_autodetect_only_when_omitted_and_consume_once(self):
        with pilot.connection() as info:
            app = self.make(info)
            app.shop = Mock()
            app.shop.scan.return_value = (None, {"screen":"shop", "actualDifficulty":19})
            app.shop.run.return_value = {"op":"review"}
            plan = app.work / "plan.json"
            for difficulty in (None, 8):
                state = {} if difficulty is None else {"actualDifficulty":difficulty}
                plan.write_text(json.dumps({"state":state, "order":{"round":1}}), encoding="utf-8")
                app.action("roll")
                self.assertEqual(app.shop.run.call_args.args[0]["actualDifficulty"], difficulty or 19)
                with self.assertRaises(ValueError):
                    app.action("roll")
            self.assertEqual(app.shop.run.call_count, 2)
            app.shop.scan.assert_called_once()
            self.assertEqual(len(list(app.records.glob("plan_*.json"))), 2)
            app.shop.scan.return_value = (None, {"screen":"battle"})
            plan.write_text('{"state":{},"order":{}}', encoding="utf-8")
            with self.assertRaises(ValueError):
                app.action("roll")
            self.assertEqual(app.shop.run.call_count, 2)

    def test_difficulty_must_match_both_frames(self):
        state = dict(mode="个人20", bans=[], custom={}, map="m03", protocol="小贾斯汀",
                     types=[], layers={}, roster=[], life=23, hires=0, round=1, level=1, coins=4)
        order = dict(round=1, weights={"镜匠":100,"随身身份牌":0,"野鬃":5,"灰喉":5}, rolls=1)
        for n in (1, 12, 15, 16, 17, 18, 19, 20, None, 0, True, "17", 100):
            with self.subTest(difficulty=n):
                s = dict(state, actualDifficulty=n)
                obs = dict(s, screen="shop", remaining=8, store=["随身身份牌","野鬃","灰喉","灰喉"])
                plan = prepare(s, order)
                expected = "roll" if type(n) is int and 1 <= n <= 99 else "review"
                self.assertEqual(confirmed(plan, obs, obs, 0)["op"], expected)
                bad = dict(obs, actualDifficulty=7)
                self.assertEqual(confirmed(plan, obs, bad, 0)["op"], "review")
                self.assertEqual(confirmed(plan, bad, bad, 0)["op"], "review")

    @unittest.skipUnless(os.name == "nt", "Windows 启动器")
    def test_launcher_help_outside_repository(self):
        result = subprocess.run(
            ["cmd.exe", "/d", "/c", str(ROOT / "启动/启动实战接管.cmd"), "--help"],
            cwd=self.root, input="\n", capture_output=True, encoding="utf-8", timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--attach", result.stdout)

    @unittest.skipUnless((LOCAL_HISTORY / "个人15_第2轮_五次刷新/第5刷.png").is_file(), "无本地截图")
    def test_main_from_archived_frame(self):
        from stronghold.live.live import load_image
        from stronghold.live.maa_reader import MaaReader
        frame = load_image(LOCAL_HISTORY / "个人15_第2轮_五次刷新/第5刷.png")
        stream = io.StringIO("scan\nnew\nlook\nquit\n")
        with MaaReader(live=False) as reader:
            reader.hwnd = 34
            reader.capture = lambda: frame
            with patch("stronghold.live.maa_reader.MaaReader", return_value=contextlib.nullcontext(reader)), \
                 patch("sys.stdin", stream):
                self.assertEqual(pilot.main(["--output", str(self.root)]), 0)
        self.assertIn('"actualDifficulty":15', self.stdout.getvalue())
        self.assertIn('"round":2', self.stdout.getvalue())
        self.assertEqual(len(list(self.root.glob("*/current.jpg"))), 2)
        self.assertEqual(len(list(self.root.glob("*/记录/*.jpg"))), 4)
        self.assertEqual(maa.status()["state"], "stopped")
        self.assertFalse(self.game.sent)
        self.uac.assert_called_once()
