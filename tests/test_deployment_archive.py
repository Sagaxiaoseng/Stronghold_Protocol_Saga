"""实战档案回归。原图只做只读判读。故障注入用模拟端口，不产生游戏输入。"""
import json
from collections import Counter
from contextlib import ExitStack
from itertools import combinations
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch

from stronghold.autonomous.deployment_replay import _checkpoint, _path, audit, transactions
from stronghold.live import auto_place, placement
from stronghold.live.deploy_recovery import DeploymentGuard
from stronghold.live.identity import position
from stronghold.paths import LOCAL, MAA_MODELS, MAA_PACKAGES

ROOTS = [LOCAL / "实战接管" / name for name in
         ("20261231_075529_2u35k7hz", "20261231_084834_iiz4_e2a")]
HAS_LOGS = all((root / "solo" / "decisions.jsonl").is_file() for root in ROOTS)


class SimulatedPort:
    """把指定动作实际落格后再中断读回。复读可返回一致资料，也可返回冲突。"""
    def __init__(self, pilot, roster, goal, lost, conflict, hidden):
        self.pilot = pilot
        self.actors = {position(u): (u["uid"], u["name"]) for u in roster}
        self.target = {i: d for i, name, x, y, d in goal}
        self.lost = (lost,) if isinstance(lost,int) else lost
        self.conflict = conflict
        self.hidden = hidden
        self.calls = []
        self.inspections = []
        self.range_proof = None

    def click(self, *args):
        pass

    def occupied(self, mover, loc):
        if loc != {uid: p for p, (uid, _) in self.actors.items()}:
            raise AssertionError("落点不同步")
        return self.stable()[1], {p: p for p in self.actors}

    def stable(self):
        # 模拟选向成功。无移动批次单独隐藏一名干员的脚下箭头。
        return None, {p: self.target.get(i) if name != self.hidden else None
                      for p, (i, name) in self.actors.items()}

    def inspect(self, pos, name):
        self.range_proof = None
        uid, actual = self.actors[pos]
        self.inspections.append((pos, actual))
        if actual != name:
            raise AssertionError("验错了格子")
        if self.conflict:
            if not self.hidden:
                raise ValueError("模拟复读实名冲突")
            return
        if isinstance(pos, tuple):
            self.range_proof = (pos, name, self.target.get(uid))

    def _swap_checks(self, src, dst):
        pass

    def move(self, src, dst, name, direction=None, other=None, **kwargs):
        actor = self.actors.pop(src)
        replaced = self.actors.pop(dst, None)
        if actor[1] != name or (replaced and replaced[1]) != other:
            raise AssertionError("重复拖动或交换对象不匹配")
        if replaced:
            self.actors[src] = replaced
        self.actors[dst] = actor
        self.calls.append((actor[0], src, dst, replaced and replaced[0]))
        if len(self.calls) in self.lost:
            self.guard.attempted = True
            raise placement.UnclearLanding("模拟角标短时缺失")
        return dict(verified=True, unit=name, at=dst, facing=direction, swapped=other)

    withdraw = move


def exercise(work, state, event, steps, lost, conflict):
    goal = event["action"]["units"]
    pilot = SimpleNamespace(work=work, map_profile={}, before_input=lambda: None,
                            layout_hint=dict(units=goal, steps=steps, risk=event["risk"]))
    hidden = None if lost else next(name for _, name, *_ in goal if name in ("摆渡人", "风絮"))
    port = SimulatedPort(pilot, state["roster"], goal, lost, conflict, hidden)
    with ExitStack() as stack:
        for module, attribute, fn in (
                (auto_place, "Verified", lambda *a: port),
                (auto_place, "check_copies", lambda *a: (state["roster"], [], [])),
                (auto_place, "check_view", lambda *a: None),
                (auto_place, "occupied", port.occupied),
                (auto_place, "face", lambda img, p: img[p]),
                (placement, "face", lambda img, p: img[p]),
                (DeploymentGuard, "view", lambda guard, mover, img: {
                    p: (p, 0) if isinstance(p, int) else p for p in img}),
                (auto_place.time, "sleep", lambda *a: None)):
            stack.enter_context(patch.object(module, attribute, fn))
        result = auto_place.execute(pilot, state, from_shop=True, repair_turns=True,
                                    check_names=event["action"].get("checkCopies", ()))
    return port, result


@skipUnless(HAS_LOGS, "需要本地 20261231 双局记录")
class ArchivedDeployments(TestCase):
    def test_fallback_never_reuses_prepurchase_positions_after_other_deployments(self):
        from stronghold.autonomous.replay import _lines
        records=list(_lines(ROOTS[0] / "solo" / "decisions.jsonl"))
        by_revision={e["revision"]:e for e in records}
        self.assertEqual(_checkpoint(ROOTS[0],by_revision[15],by_revision[14])[0]["coins"],2)
        for rev in (8,17,32):
            with self.assertRaises(ValueError):
                _checkpoint(ROOTS[0],by_revision[rev],by_revision[rev-1])

    @skipUnless(MAA_MODELS.is_dir() and MAA_PACKAGES.is_dir(), "需要本地 Maa 离线识别资源")
    def test_recorded_observations(self):
        data = json.loads(json.dumps(audit(ROOTS)))
        self.assertEqual(data["counts"], Counter(verified=9, pair=3, route=1, single=8, missing=5))
        cases = {r["revision"]: r for r in data["rows"] if r["result"] != "verified"}
        self.assertEqual(cases[62]["tapOffset"], 14)
        self.assertEqual(cases[98]["rangeFacing"][0]["name"], "褐果")
        self.assertNotIn("褐果", cases[98]["evidence"])
        self.assertEqual([r["revision"] for r in cases.values() if r["result"] == "missing"],
                         [43, 45, 51, 69, 98])

    def plans(self):
        for root in ROOTS:
            for row, args in transactions(root):
                if row["priorStatus"] == "verified":
                    continue
                self.assertIsNotNone(args)
                event, previous, *_ = args
                state, _ = _checkpoint(root, event, previous)
                _, steps, paths = _path(state, event["action"]["units"])
                moves = [step for step in steps if step["op"] != "turn"]
                expected = [(step["uid"], paths[k][step["uid"]], paths[k+1][step["uid"]], step.get("other"))
                            for k, step in enumerate(moves)]
                yield state, event, steps, expected

    def test_recovery_does_not_repeat_any_prefix(self):
        tested = Counter()
        for state, event, steps, expected in self.plans():
            tested["cases"] += 1
            for lost in range(1, len(expected)+1) if expected else [0]:
                for conflict in (False, True):
                    with self.subTest(revision=event["revision"], step=lost, conflict=conflict), TemporaryDirectory() as d:
                        port, report = exercise(Path(d), state, event, steps, lost, conflict)
                        self.assertEqual(report["op"], "review" if conflict else "placed", report.get("why"))
                        self.assertEqual(port.calls, expected[:lost] if conflict else expected)
                        self.assertEqual(len(report["completed"]), max(0, lost-1) if conflict else len(expected))
                        self.assertEqual(len(report["progress"]), len(report["completed"]))
                        self.assertEqual((Path(d) / "placed_state.json").is_file(), not conflict)
                        self.assertTrue(port.inspections)
                        if conflict and lost:
                            self.assertEqual(report["inFlight"]["uid"], expected[lost-1][0])
                        if not conflict and lost:
                            self.assertEqual(len(port.inspections), 2 if expected[lost-1][3] is not None else 1)
                        tested["conflict" if conflict else "recover"] += 1
        self.assertEqual(tested, Counter(cases=17, recover=52, conflict=52))

    def test_multiple_losses_share_one_batch_limit(self):
        tested = Counter()
        for state, event, steps, expected in self.plans():
            for number in (2, 3):
                for lost in combinations(range(1, len(expected)+1), number):
                    with self.subTest(revision=event["revision"], steps=lost), TemporaryDirectory() as d:
                        port, report = exercise(Path(d), state, event, steps, lost, False)
                        self.assertEqual(report["op"], "placed" if number == 2 else "review")
                        self.assertEqual(port.calls, expected if number == 2 else expected[:lost[-1]])
                        self.assertEqual(sum(e["event"] == "verifiedLanding" for e in report["recovery"]), 2)
                        if number == 3:
                            self.assertEqual(report["inFlight"]["uid"], expected[lost[-1]-1][0])
                            self.assertEqual(len(report["progress"]), lost[-1]-1)
                            self.assertFalse((Path(d)/"placed_state.json").exists())
                        tested[number] += 1
        self.assertEqual(tested, Counter({2: 77, 3: 68}))
