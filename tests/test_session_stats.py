"""合成 Pilot 日志，离线验证操作量统计。"""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from stronghold.live.session_stats import main, summarize


class SessionStatsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.records = self.root / "记录"
        self.records.mkdir()

    def write(self, commands, baseline=20):
        starts = []
        ends = [[0, "initial", "open", "ready", baseline, True]] if baseline is not None else []
        errors = []
        for i, (cmd, count, error) in enumerate(commands):
            starts.append([4*i+1, cmd])
            if count is not None:
                ends.append([4*i+2, f"t{i}", cmd, "ready", count, True])
                errors.append(f"t{i} {cmd} ready {count} True {error}\n")
        for name, rows in (("start", starts), ("end", ends)):
            (self.records / (name + ".jsonl")).write_text(
                "".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8-sig")
        (self.records / "log.txt").write_text("".join(errors), encoding="utf-8")

    def test_deltas_on_cancel_and_review(self):
        self.write([("100 200;w.4;100 300;100 400", 21, "已中断"),
                    ("roll", 21, ""), ("roll", 24, ""), ("w1;look", 24, "")])
        events = [
            dict(id="a", decision={"op": "review"}),
            dict(id="b", decision={"op": "roll"}),
            dict(id="b", decision={"op": "buy"}),
            dict(id="b", bought="余", verified=True),
            dict(id="b", freeze="余", verified=False),
        ]
        (self.root / "rolls.jsonl").write_text(
            "".join(json.dumps(row) + "\n" for row in events), encoding="utf-8")
        stats = summarize(self.records)
        self.assertEqual(stats["inputs"], 4)
        self.assertEqual(stats["bySource"]["directed"]["inputs"], 1)
        self.assertEqual(stats["bySource"]["autonomous"],
                         dict(batches=2, inputs=3, seconds=2, inputPct=75, commandTimePct=50))
        self.assertEqual(stats["errors"], {"已中断": 1})
        self.assertEqual(stats["rollLog"], dict(runs=2, decisions=dict(review=1, roll=1, buy=1),
                                                 verifiedBuys=1, verifiedFreezes=0))
        self.assertEqual(stats["commandSeconds"], 4)
        self.assertEqual(stats["gapSeconds"], 9)
        self.assertEqual(stats["elapsedSeconds"], 13)

    def test_reused_session_and_mixed_commands(self):
        self.write([("new", 200, ""), ("auto", 205, ""), ("autoplace 12", 207, ""),
                    ("watch 30", 207, ""), ("skill 3;look", 208, ""),
                    ("roll;123 234", 211, ""), ("scan", 212, "")], baseline=None)
        with contextlib.redirect_stdout(io.StringIO()) as output:
            main([str(self.root), "--json"])
        stats = json.loads(output.getvalue())
        self.assertEqual(stats["inputs"], 12)
        self.assertEqual(stats["bySource"]["autonomous"]["inputs"], 7)
        self.assertEqual(stats["bySource"]["observe"]["batches"], 2)
        self.assertEqual(stats["bySource"]["unknown"]["inputs"], 4)
        self.assertEqual(stats["bySource"]["directed"]["inputs"], 1)

    def test_recovery_click_and_passive_time_are_split(self):
        self.write([("fight 11",22,"")])
        (self.records/"ready.jsonl").write_text(json.dumps(dict(clicks=2,time=1.3,recovered=True)))
        (self.records/"watch.jsonl").write_text(json.dumps([1.4,1.9,"fight 11",{}]))
        stats=summarize(self.records)
        self.assertEqual(stats["bySource"]["directed"]["inputs"],1)
        self.assertEqual(stats["bySource"]["autonomous"]["inputs"],1)
        self.assertEqual(stats["bySource"]["observe"]["seconds"],.5)
        self.assertEqual(stats["readyRecovered"],1)
        self.assertEqual(stats["commandSeconds"],1)

    def test_recovery_log_and_handoffs(self):
        from stronghold.live.action_audit import audit
        self.write([("fight 11",22,""),("auto fight",26,"")])
        (self.records/"ready.jsonl").write_text(json.dumps(dict(clicks=2,time=1.3,recovered=True)))
        (self.records/"watch.jsonl").write_text(json.dumps([5.2,5.8,"auto fight",{}]))
        attempts=[dict(id="a",stage="retry",recovery="roll"),
                  dict(id="a",stage="receipt",recovery="roll",verified=True),
                  dict(id="b",stage="retry",recovery="confirm")]
        (self.root/"rolls.jsonl").write_text("".join(json.dumps(x)+"\n" for x in attempts))
        s=summarize(self.root)
        self.assertEqual(s["rollLog"]["recovery"]["confirm"]["unresolved"],1)
        self.assertEqual(s["rollLog"]["recovery"]["roll"]["confirmed"],1)
        self.assertEqual(s["bySource"]["autonomous"]["inputs"],5)
        self.assertEqual(s["bySource"]["autonomous"]["seconds"],.4)
        self.assertEqual(audit(self.root)["rounds"][-1]["directed"],1)

    def test_empty_and_unfinished(self):
        self.write([("scan", 20, ""), ("auto", None, "")])
        stats = summarize(self.root)
        self.assertTrue(stats["notes"])
        self.assertEqual(stats["batches"], 1)
        self.assertIsNone(stats["bySource"]["autonomous"]["inputPct"])
        with contextlib.redirect_stdout(io.StringIO()) as output:
            main([str(self.root)])
        self.assertIn("不能据此推算模型用时", output.getvalue())

    def test_refuse_to_attribute_missing_or_reset_inputs(self):
        self.write([("roll", 19, "")])
        with self.assertRaisesRegex(ValueError, "计数回退"):
            summarize(self.root)
        self.write([("roll", 53, "")], baseline=None)
        with self.assertRaisesRegex(ValueError, "初始快照"):
            summarize(self.root)
        self.write([("roll", None, ""), ("auto", 22, "")])
        with self.assertRaisesRegex(ValueError, "不一致"):
            summarize(self.root)
