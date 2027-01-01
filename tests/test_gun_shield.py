"""六炎仅用于可破隐秘铳元素盾的排阵。全程离线。"""
import unittest

from stronghold.strategy.end_turn import closing, formation_plan
from tests.test_three_n20_lessons import scene


def gun(**overrides):
    s = scene("风絮@22 仇白*@31 余@51 夕*@42 黍@41 烛煌*@32", maxBoard=6,
              level=5, round=15, types=[], bans=[], boss="boss_9", layers={"炎":260,"灵巧":180})
    return dict(s, **overrides)


class GunShieldTests(unittest.TestCase):
    def test_actual_poses_can_turn_a_failed_opening_into_a_break(self):
        s = gun(boss="boss_2", hidden="boss_9")
        plan = formation_plan(s, width=1, passes=1)
        self.assertFalse(plan["before"]["yanShield"]["canBreak"])
        a = plan["after"]
        self.assertEqual(a["active"]["炎"], 6)
        proj = a["yanShield"]
        self.assertEqual((proj["target"], proj["beforeSec"], proj["disabledSec"]), ("SP14",20,25))
        self.assertGreaterEqual(proj["projectedBar"], 1000)
        self.assertFalse(any("避开六炎" in v for v in plan["flags"]))
        self.assertTrue(closing(s)["yanShield"]["canBreak"])

    def test_ordinary_gun_other_leaders_and_uncertainty_keep_fallback(self):
        for kwargs in (dict(round=14,boss="boss_2"),dict(boss="boss_15"),dict(uncertain=True),
                       dict(protocol="望「黑白相易」")):
            with self.subTest(kwargs=kwargs):
                a = formation_plan(gun(**kwargs), width=1, passes=1)
                self.assertEqual(a["after"]["active"]["炎"], 5)
                self.assertIsNone(a["after"]["yanShield"])
                self.assertTrue(any(step["op"]=="bench" for step in a["steps"]))

    def test_explicit_wave_does_not_substitute_other_shields(self):
        groups = [dict(id="enemy_9017_achunt_2", count=1, raw=[8,2], first=.1)]
        for k in ("enemy_9018_actrpa", "enemy_9020_actrpc"):
            groups.append(dict(id=k, count=1, first=0, raw=[8,3], route=2))
        a = formation_plan(gun(wave="h08_02_s", groups=groups), width=1, passes=1)
        self.assertLess(a["after"]["active"]["炎"], 6)

    def test_low_damage_never_falls_back_to_current_six(self):
        s = gun()
        for u in s["roster"]:
            u["currentAtk"] = 5
        plan = formation_plan(s, width=1, passes=1)
        self.assertFalse(plan["before"]["yanShield"]["canBreak"])
        self.assertEqual(plan["after"]["active"]["炎"], 5)

    def test_separate_bars_and_real_facing_even_when_pinned(self):
        s = gun()
        for u in s["roster"]:
            u.update(fixed=True, currentAtk=2000 if u["name"]=="烛煌" else 10)
        # 三次 400 点若简单加和已经过线，但不同元素不能合并。
        with self.assertRaisesRegex(ValueError, "六炎"):
            formation_plan(s, width=1, passes=1)
        caster = s["roster"][-1]
        caster["currentAtk"] = 5000
        a = formation_plan(s, width=1, passes=1)
        self.assertEqual(a["after"]["yanShield"]["projectedBar"], 1000)
        self.assertIn(dict(uid=6,hits=3,epPerHit=1000), a["after"]["yanShield"]["hits"])
        caster["facing"] = "左"
        with self.assertRaisesRegex(ValueError, "六炎"):
            formation_plan(s, width=1, passes=1)
