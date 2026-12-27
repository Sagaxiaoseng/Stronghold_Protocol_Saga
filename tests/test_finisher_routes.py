"""离线核对主线、终端购买和最后一张的出售保护。"""
import unittest

from stronghold.market.economy import evaluate, priorities
from stronghold.market.roll_policy import decide, prepare
from stronghold.market.sale_value import sale_values, sale_warning
from stronghold.strategy.miracle import market
from stronghold.strategy.ratings import Ratings
from stronghold.strategy.team_routes import select, with_plan
from tests.test_combat_routes import lineup
from tests.test_economy import SAFE


CHEN = "赤刃明霄陈"
MAGES = "华法琳 霍尔海雅 空弦"
FIRE = "华法琳 风絮 仇白 余 W"
LAYERS = {"精准":60, "灵巧":55, "奥术":65}
FIRE_LAYERS = {"炎":130, "灵巧":65}


def state(names, **kwargs):
    options = dict(round=11, level=5, custom={CHEN:5}, layers=LAYERS.copy())
    return lineup(names, **{**options, **kwargs})


class FinisherRoutes(unittest.TestCase):
    def test_supports_choose_the_mage_and_replace_previous_plan(self):
        for helpers, home, old, carry, other in [
            ("薇薇安娜 车尔尼", "莱塔尼亚", "谢拉格", "艾雅法拉", "圣聆初雪"),
            ("凛御银灰 耶拉", "谢拉格", "莱塔尼亚", "圣聆初雪", "艾雅法拉"),
        ]:
            with self.subTest(home=home):
                s = state(MAGES+" "+helpers, layers={**LAYERS, home:60},
                          previousRoute="精灵奥"+old)
                q = Ratings(s, SAFE)
                pick = q.routes["picks"][0]
                self.assertTrue(q.routes["pivot"])
                self.assertEqual(pick["name"], "精灵奥"+home)
                self.assertEqual(set(pick["goals"]), {*LAYERS, home})
                self.assertEqual(pick["finishers"][0], carry)
                self.assertNotIn(CHEN, pick["finishers"])
                self.assertNotIn(home, q.active)  # 商店里最后一名尚未上场
                self.assert_priority(s, q, carry, other)

    def assert_priority(self, s, q, carry, other):
        row = q.next_copy(carry)
        self.assertEqual(row["lineup"]["role"], "输出核心")
        self.assertTrue(row["lineup"]["routePriority"])
        self.assertGreater(row["buyScore"], q.next_copy(other)["buyScore"])
        # 空店也要计入找牌收益，不能等实际刷出才标为目标。
        self.assertIn(carry, priorities(s, market(s), q)[2])
        self.assertEqual(evaluate(s, SAFE)["latePlan"]["carry"][0], carry)

    def test_chen_without_kjerag_and_no_mixed_goals(self):
        s = state(FIRE, layers=FIRE_LAYERS)
        q = Ratings(s, SAFE)
        self.assertNotIn("谢拉格", q.active)
        self.assertEqual(q.routes["picks"][0]["name"], "炎灵巧")
        self.assertEqual(set(with_plan(s)["bondGoals"]), {"炎", "灵巧"})
        self.assert_priority(s, q, CHEN, "圣聆初雪")

    def test_no_custom_chen_does_not_create_a_phantom_carry(self):
        s = state(FIRE, custom={}, layers=FIRE_LAYERS)
        q = Ratings(s, SAFE)
        for pick in q.routes["picks"]:
            self.assertNotIn(CHEN, pick.get("finishers", []))
            self.assertNotIn(CHEN, pick["seek"])
        self.assertNotIn(CHEN, priorities(s, market(s), q)[2])
        late = evaluate(s, SAFE).get("latePlan") or {}
        self.assertNotEqual(late.get("line"), "炎灵巧")
        self.assertNotIn(CHEN, late.get("carry", []))

    def test_dusk_and_incidental_yan_do_not_override_mages(self):
        for extra in ("夕", "夕 余 风絮"):
            with self.subTest(extra=extra):
                s = state(MAGES+" 薇薇安娜 车尔尼 "+extra)
                self.assertEqual("炎" in s["active"], extra != "夕")
                planned = with_plan(s)
                self.assertNotIn("炎", planned["bondGoals"])
                self.assertEqual(evaluate(s, SAFE)["latePlan"]["carry"][0], "艾雅法拉")

    def test_banned_requested_carry_redirects_to_available_mage(self):
        s = state(MAGES+" 薇薇安娜 车尔尼", route="精灵奥莱", banned=["艾雅法拉"])
        plan = select(s)
        self.assertIn("精灵奥莱塔尼亚", plan["blocked"])
        pick = plan["picks"][0]
        self.assertEqual(pick["name"], "精灵奥谢拉格")
        self.assertEqual(pick["finishers"][0], "圣聆初雪")
        self.assertNotIn("艾雅法拉", pick["finishers"]+pick["seek"])

    def test_blaze_can_complete_swift_at_200_but_not_before(self):
        s = state(FIRE, custom={}, level=6, store=["烛煌"], layers={**FIRE_LAYERS, "迅捷":199})
        self.assertNotIn("迅捷", s["active"])  # 只有 W，烛煌可以补第二人。
        self.assertIn("炎迅捷", select(s)["blocked"])
        self.assertFalse(Ratings(s, SAFE).next_copy("烛煌")["lineup"]["routePriority"])
        s = dict(s, layers={**FIRE_LAYERS, "迅捷":200})
        q = Ratings(s, SAFE)
        self.assertEqual(q.routes["picks"][0]["name"], "炎迅捷")
        self.assertTrue(q.next_copy("烛煌")["lineup"]["routePriority"])
        self.assertIn("迅捷", q.next_copy("烛煌")["newTiers"])

    def test_swift_needs_support_and_does_not_target_sixth_tier_at_five(self):
        layers = {**FIRE_LAYERS, "迅捷":200}
        missing = state("风絮 仇白 余", level=6, route="烛煌", layers=layers)
        self.assertIn("炎迅捷", select(missing)["blocked"])
        s = state(FIRE, level=5, route="烛煌", layers=layers)
        q = Ratings(s, SAFE)
        self.assertEqual(q.routes["picks"][0]["name"], "炎迅捷")
        self.assertNotIn("烛煌", priorities(s, market(s), q)[2])

    def test_shop_checks_unlisted_carry_and_respects_explicit_zero(self):
        s = state(MAGES+" 薇薇安娜 车尔尼", store=["雪祀之衣", "艾雅法拉", "-", "-", "-", "-"])
        for weights, expected in [({"华法琳":60}, "review"), ({"艾雅法拉":80}, "buy"),
                                  ({"艾雅法拉":0}, "roll")]:
            with self.subTest(weights=weights):
                plan = prepare(s, dict(round=11, risk="宽裕", weights=weights, rolls=1))
                action = decide(plan, dict(s, screen="shop", remaining=8), preview=True)
                self.assertEqual(action["op"], expected)
                if expected != "roll":
                    self.assertEqual(action["name"], "艾雅法拉")

    def test_no_priority_for_fixed_board_or_fourth_copy(self):
        base = MAGES+" 薇薇安娜 车尔尼"
        full = state(base, maxBoard=5)
        for u in full["roster"]:
            u["fixed"] = True
        for s in (full, state(base+" 艾雅法拉*")):
            row = Ratings(s, SAFE).next_copy("艾雅法拉")
            self.assertFalse(row["lineup"]["routePriority"])
        pair = Ratings(state(base+" 艾雅法拉 艾雅法拉"), SAFE).next_copy("艾雅法拉")
        self.assertTrue(pair["elite"])
        self.assertTrue(pair["lineup"]["routePriority"])

    def test_last_copy_protected_in_reserve_and_group_sales(self):
        for names, carry, layers in [(FIRE, CHEN, FIRE_LAYERS),
                                      (MAGES+" 薇薇安娜 车尔尼", "艾雅法拉", LAYERS)]:
            with self.subTest(carry=carry):
                s = state(names, round=15, layers=layers)
                first = len(s["roster"])
                s["roster"].append(dict(name=carry, uid=first+1, elite=False))
                book = sale_values(Ratings(s, SAFE))
                self.assertTrue(book["rows"][first]["keep"])
                s["roster"].append(dict(name=carry, uid=first+2, elite=False))
                book = sale_values(Ratings(s, SAFE))
                self.assertIsNone(sale_warning(book, {first}))
                self.assertIn(carry, sale_warning(book, {first, first+1}))
