"""用 N20 双路重甲波次验证战前试算，不依赖本地战绩或游戏窗口。"""
import random
import unittest
from copy import deepcopy
from unittest.mock import patch

from stronghold.core.board import Board, planner
from stronghold.strategy import danger_lineup
from stronghold.strategy.move_plan import shortest


def armored_wave():
    # 预排 8 人和 5 张整备区卡，未使用战后层数。
    names = "霜叶 陨星 镜匠 莎草 星源 卡达 云迹 水月 风絮 拉普兰德 山 深巡 铸铁".split()
    positions = (33, 0, 11, 21, 0, 22, 23, 0, 13, 12, 0, 32, 0)
    roster = []
    slots = iter((5, 2, 1, 4, 6))
    for uid, (name, pos) in enumerate(zip(names, positions), 1):
        u = dict(uid=uid, name=name, pos=list(divmod(pos, 10)) if pos else None,
                 elite=name in ("云迹", "拉普兰德"), equipment=[],
                 facing={33: "下", 21: "上"}.get(pos, "右"))
        if not pos:
            u["slot"] = next(slots)
        roster.append(u)
    groups = []
    for lane, times in (("下", [2, 28, 62, 37, 42]), ("上", [11, 17, 27, 9])):
        for i, t in enumerate(times):
            enemy = "enemy_1045_hammer_2" if i == len(times) - 1 else "enemy_1061_zomshd"
            groups.append(dict(id=enemy, first=t, spacing=0, count=1, gate=lane,
                               raw=[8, 0 if lane == "下" else 3], source="N"))
    return dict(round=8, life=21, wave="h01", map="m04", mode="个人20", types=["致命", "频次"],
                protocol="小贾斯汀", roster=roster, groups=groups, maxBoard=8,
                bans="卡西米尔 谢拉格 莱塔尼亚 乌萨斯 维多利亚 精准 坚守 远见 奥术 不屈".split(),
                layers={"叙拉古": 6, "灵巧": 51, "奇迹": 24, "聚合": 7})


def run_preview(s, budget=48):
    return danger_lineup.refine_lineup(s, Board("m04"), planner.from_state(s), 85,
                                       max_trials=budget)


class DangerLineupTests(unittest.TestCase):
    def test_armored_wave_replans_without_drawing_or_mutating(self):
        s = armored_wave()
        state = deepcopy(s)
        rng = random.getstate()
        result = run_preview(s)
        self.assertEqual(state, s)
        self.assertEqual(rng, random.getstate())
        self.assertTrue(result["changed"])
        self.assertLessEqual(result["trials"], 48)
        self.assertLess(result["after"]["loss"], result["before"]["loss"])
        self.assertGreater(result["after"]["killed"], result["before"]["killed"])
        roster = result["roster"]
        self.assertEqual([u["uid"] for u in s["roster"]], [u["uid"] for u in roster])
        self.assertEqual(sorted(u["slot"] for u in roster if not u["pos"]), [1, 2, 4, 5, 6])
        field = [u for u in roster if u["pos"]]
        self.assertEqual(8, len(field))
        self.assertTrue(any(u["name"] in ("铸铁", "星源") for u in field))
        self.assertTrue(shortest(Board("m04"), s["roster"], field))

    def test_budget_and_tie_keep_original(self):
        s = armored_wave()
        s["roster"][1]["name"] = "镜匠"  # 不同 uid，不按同名去重
        with patch.object(danger_lineup, "fight", wraps=danger_lineup.fight) as evaluate:
            result = run_preview(s, 1)
            self.assertEqual(1, evaluate.call_count)
        self.assertEqual(result["before"], result["after"])
        self.assertFalse(result["changed"])
        self.assertEqual(s["roster"], result["roster"])

    def test_preserve_pinned_and_duplicate_units(self):
        s = armored_wave()
        s["roster"][1]["name"] = "镜匠"
        s["protectedUids"] = [u["uid"] for u in s["roster"] if u["pos"]]
        before = set(s["protectedUids"])
        result = run_preview(s, 7)
        self.assertEqual(before, {u["uid"] for u in result["roster"] if u["pos"]})
        self.assertLessEqual(result["trials"], 7)

    def test_skip_without_preview_or_on_boss(self):
        s = armored_wave()
        for change in (dict(round=14), dict(round=15), dict(groups=[])):
            result = run_preview(dict(s, **change))
            self.assertEqual(0, result["trials"])
            self.assertEqual(s["roster"], result["roster"])

    def test_junction_and_wall_are_not_two_front_lines(self):
        board = Board("m04")
        s = armored_wave()
        guards = danger_lineup._guarded(s["roster"], board)
        self.assertIn(("上", "汇合前"), guards)
        self.assertIn(("下", "汇合前"), guards)
        for u in s["roster"]:
            if u["pos"] in ([3, 3], [3, 2], [2, 3]):
                u["pos"] = None
        self.assertEqual({("上", "全路"), ("下", "全路")},
                         danger_lineup._guarded(s["roster"], board))
        wall = dict(name="镜匠", pos=[1, 2])
        self.assertFalse(danger_lineup._guarded([wall], board))

    def test_reject_closed_tile_or_duplicate_uid(self):
        for change in (dict(pos=[1, 4]), dict(uid=2), dict(pos=[1, 1])):
            s = armored_wave()
            s["roster"][0].update(change)
            with self.assertRaises(ValueError):
                run_preview(s)
