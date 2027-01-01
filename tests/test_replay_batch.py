"""离线对照只依赖原阵容和实际记录的成对商店读数。"""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from stronghold.live.replay_batch import main, replay
from stronghold.market.roll_policy import prepare


class ReplayBatchTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / "计划").mkdir()
        self.key = "R01_123"
        self.state = dict(bans=[], custom={}, protocol="小贾斯汀", map="m03", mode="个人20",
                          actualDifficulty=20, types=[], route="自动", layers={}, roster=[],
                          life=23, hires=0, round=1, level=1, coins=4)
        self.order = dict(round=1, weights={"镜匠": 100, "野鬃": 5, "灰喉": 5, "随身身份牌": 0},
                          rolls=4, low=90, high=99, maxBuys=1)
        self.shop = dict(screen="shop", round=1, actualDifficulty=20, life=23, level=1,
                         remaining=8, coins=4, store=["随身身份牌", "野鬃", "灰喉", "镜匠"])
        self.events = self.root / "rolls.jsonl"

    def save(self, *events):
        plan = self.root / "计划" / (self.key + ".json")
        plan.write_text(json.dumps(dict(state=self.state, plan=dict(orders=self.order))),
                        encoding="utf-8-sig")
        self.events.write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8-sig")

    def event(self, n, op, cost=None, **updates):
        obs = dict(self.shop, **updates)
        return dict(id=self.key, n=n, first=obs, obs=obs, decision=dict(op=op, cost=cost))

    def test_historical_cost_not_counterfactual_purchase(self):
        self.order.update(free=1)
        self.save(self.event(0, "roll", 0), self.event(1, "roll", 1),
                  self.event(2, "review", coins=3))
        before = self.events.read_bytes()
        with patch("stronghold.live.replay_batch.prepare", wraps=prepare) as setup:
            report = replay(self.root)
        config = setup.call_args.args[1]
        self.assertEqual((config["low"], config["high"], config["maxBuys"]), (68, 84, 3))
        self.assertEqual(config["weights"], self.order["weights"])
        self.assertEqual(report["old"], {"roll": 2, "review": 1})
        self.assertEqual(report["new"], {"buy": 3})
        self.assertEqual([row["free"] for row in report["rows"]], [1, 0, 0])
        self.assertEqual(report["rows"][-1]["new"]["name"], "镜匠")
        self.assertEqual(before, self.events.read_bytes())

    def test_mismatch_review_and_after_buy_no_guess(self):
        changed = self.event(1, "buy", 2, coins=3)
        changed["first"] = dict(changed["obs"], store=["随身身份牌", "野鬃", "野鬃", "镜匠"])
        self.save(self.event(0, "roll", 1), changed, dict(id=self.key, bought="镜匠", verified=True),
                  self.event(1, "review", coins=1))
        report = replay(self.root)
        self.assertEqual(report["samples"], 2)
        self.assertEqual(report["rows"][-1]["new"]["op"], "review")
        self.assertEqual(report["skipped"][0]["count"], 1)

    def test_cycle_report_is_not_an_extra_purchase(self):
        self.save(self.event(0, "review"))
        with patch("stronghold.live.replay_batch.confirmed",
                   return_value=dict(op="buy", name="野鬃", cycle=True, cost=2)), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            main([str(self.root), "--json"])
        report = json.loads(output.getvalue())
        self.assertEqual(report["new"], {"cycle": 1})
        self.assertGreaterEqual(report["msPerSample"], 0)

    def test_missing_frame_skip_and_empty_log(self):
        sample = self.event(0, "roll", 1)
        del sample["first"]
        self.save(sample, self.event(1, "review", coins=3))
        report = replay(self.root)
        self.assertEqual(report["skipped"][0]["count"], 2)
        self.assertIsNone(report["msPerSample"])
        self.save()
        self.assertEqual(replay(self.root)["samples"], 0)

    def test_invalid_key_and_unavailable_free_roll(self):
        self.save(dict(self.event(0, "review"), id="../elsewhere"))
        with self.assertRaisesRegex(ValueError, "计划编号"):
            replay(self.root)
        self.save(self.event(0, "roll", 0), self.event(1, "review"))
        with self.assertRaisesRegex(ValueError, "刷新费用"):
            replay(self.root)
