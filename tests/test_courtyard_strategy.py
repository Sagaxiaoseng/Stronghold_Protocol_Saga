"""四合院离线回归，使用构造的个人 20 局面，不依赖战绩目录、客户端或图像识别。"""
import unittest

from stronghold.autonomous.controller import placement, readiness
from stronghold.autonomous.decision import _score, local_order
from stronghold.combat.early_bounty import THREE, TWO, preparation, target_pool
from stronghold.market.economy import evaluate
from stronghold.market.offer_value import gear_score
from stronghold.market.promotion import reward_choice
from stronghold.market.roll_policy import freeze_target, prepare
from stronghold.strategy import courtyard as c
from stronghold.strategy.end_turn import formation_plan
from stronghold.strategy.lineup_value import transfer
from stronghold.strategy.operator_traits import extra_bond
from stronghold.strategy.ratings import Ratings, activated, counts
from tests.test_economy import SAFE
from tests.test_stack_plan import state


def table(names, *, shop=(), worn=(), **kw):
    cfg = dict(round=8, level=4, coins=16, upgradeCost=6, custom={}, types=[],
               actualDifficulty=20, route="四合院", layers={"灵巧": 70, "远见": 25},
               hires=0, coinSlots=[], inventory=[], free=0, frozen=False)
    cfg.update(kw)
    s = state(names, **cfg)
    for u in s["roster"]:
        u.setdefault("facing", "右")
    if worn:
        s["roster"][0]["equipment"] = list(worn)
    s["active"] = activated(counts(s["roster"]))
    s["store"] = [dict(name=n, slot=i, kind="operator") for i, n in enumerate(shop, 1)]
    return s


def engine(extra="", *, vision=150, agility=90, **kw):
    options = dict(round=10, level=5, coins=14, layers={"灵巧": agility, "远见": vision})
    options.update(kw)
    return table("空弦* 华法琳* 华法琳 渡桥 镜匠 卡达 " + extra, **options)


def roll(s, **kw):
    turn = dict(rolls=0, dry=0, sales=0)
    orders = local_order(s, turn)
    orders.update(kw)
    plan = prepare(s, orders)
    return plan, _score(s, plan, s, s, turn).public()["action"]


class OpeningAndShop(unittest.TestCase):
    def test_two_coin_bounty_is_route_specific(self):
        s = table("镜匠 拉普兰德 卡达", round=2, level=1)
        self.assertIs(target_pool(s), TWO)
        self.assertIs(target_pool(dict(s, route="自动")), THREE)
        self.assertIs(target_pool(dict(s, route="自动", courtyard=True)), TWO)
        self.assertTrue(preparation(s, SAFE)["ready"])
        self.assertFalse(preparation(table("地灵", round=2, level=1), SAFE)["ready"])

    def test_upgrade_four_uses_wallet_and_coverage(self):
        s = table("镜匠 拉普兰德 陨星 卡达 渡桥 空弦", round=5, level=3, coins=12)
        for u, (x, y, face) in zip(s["roster"], [(4,3,"右"), (4,4,"下"), (4,1,"上"),
                                             (3,3,"右"), (3,2,"右"), (4,2,"左")]):
            u.update(pos=[x,y], facing=face)
        plan, action = roll(s)
        self.assertFalse(plan["combat"]["coverage"]["unguarded"])
        self.assertEqual((action["op"], action["level"]), ("upgrade", 4))
        for changed in (dict(coins=8), dict(remainingSeconds=7), dict(uncertain=True), dict(target="卡达")):
            with self.subTest(changed=changed):
                self.assertIsNone(evaluate(dict(s, **changed), SAFE)["courtPlan"]["upgrade"])
        self.assertIsNone(evaluate(s, dict(SAFE, verdict="高危"))["courtPlan"]["upgrade"])
        self.assertIsNone(evaluate(s, dict(SAFE, coverage={"unguarded": ["下"]}))["courtPlan"]["upgrade"])
        self.assertEqual(evaluate(dict(s, round=6, coins=6), SAFE)["courtPlan"]["upgrade"]["left"], 0)

    def test_core_copies_and_manual_exclusion(self):
        for names, wanted in [("镜匠 卡达 空弦 渡桥", 98), ("镜匠 卡达 空弦 渡桥 华法琳", 88),
                              ("镜匠 卡达 空弦 渡桥 华法琳 华法琳", 99),
                              ("镜匠 卡达 空弦 渡桥 华法琳*", 96)]:
            q = Ratings(table(names), SAFE)
            self.assertGreaterEqual(q.next_copy(c.WARF)["buyScore"], wanted)
        self.assertLessEqual(Ratings(engine(), SAFE).next_copy(c.WARF)["buyScore"], 35)
        no = engine(shop=[c.ARCHER])
        plan, action = roll(no, weights={c.ARCHER: 0})
        self.assertEqual(plan["table"][c.ARCHER]["model"], 0)
        self.assertNotEqual(action.get("name"), c.ARCHER)
        self.assertIsNone(Ratings(dict(no, route="自动"), SAFE).court)
        self.assertNotIn("courtyard", Ratings(dict(no, round=14), SAFE).next_copy(c.ARCHER))

    def test_second_different_vision_including_reserve(self):
        s = table("镜匠 卡达 空弦 华法琳 陨星 拉普兰德 空弦")
        self.assertFalse(Ratings(s, SAFE).court["vision"])
        self.assertGreaterEqual(Ratings(s, SAFE).next_copy("渡桥")["buyScore"], 91)
        s["roster"][-1]["name"] = "渡桥"
        s["active"] = activated(counts(s["roster"]))
        self.assertTrue(Ratings(s, SAFE).court["online"])

    def test_discounted_triple_depends_on_real_copies_and_reward_pool(self):
        previous = 0
        for n in range(3):
            s = engine("凯瑟琳 " * n, shop=["凯瑟琳"])
            plan, action = roll(s, risk="宽裕")
            row = plan["table"]["凯瑟琳"]
            self.assertEqual(row["cost"], 1)
            self.assertGreater(row["dynamic"], previous)
            self.assertEqual(bool(action.get("promotion")), n == 2)
            previous = row["dynamic"]
        for layers, cost in [(79, 3), (80, 2), (149, 2)]:
            row = roll(engine(vision=layers), risk="宽裕")[0]["table"]["凯瑟琳"]
            self.assertEqual(row["cost"], cost)
            self.assertLess(row["dynamic"], 60)
        self.assertEqual(Ratings(engine(banned=[c.MUSE]), SAFE).court["rewards"], [])
        self.assertNotIn("courtyard", Ratings(engine(banned=[c.MUSE]), SAFE).next_copy("凯瑟琳"))

    def test_with_warfarin_alone_leave_cash_for_archer(self):
        s = table("华法琳 卡达 镜匠 陨星 霜叶 拉普兰德 野鬃 野鬃", round=6, coins=6, shop=["野鬃"])
        plan, buy = roll(s, risk="宽裕")
        self.assertEqual((buy["name"], buy["promotion"]["tier"]), ("野鬃", 5))
        self.assertGreaterEqual(s["coins"] - buy["cost"], 4)
        thin, action = roll(dict(s, coins=5), risk="宽裕")
        self.assertLess(thin["table"]["野鬃"]["dynamic"], plan["table"]["野鬃"]["dynamic"])
        self.assertNotEqual(action.get("name"), "野鬃")

    def test_investor_progress_needs_funds_and_time(self):
        def score(who="山", **kw):
            return Ratings(engine(**kw), SAFE).next_copy(who)["buyScore"]
        start = score(vision=80)
        self.assertGreater(start, score(vision=79))
        self.assertGreater(start, score(coins=3))
        self.assertGreater(start, score(round=13))
        self.assertGreater(score(extra="老鲤"), start)
        self.assertGreater(score("锡人", extra="老鲤 山"), score(extra="老鲤"))

    def test_third_investor_before_six_reward_then_recheck(self):
        extra = "老鲤 山 凯瑟琳 凯瑟琳"
        s = engine(extra, shop=["锡人", "凯瑟琳"])
        self.assertEqual(evaluate(s, SAFE)["fivePlan"]["sequence"], ["锡人", "凯瑟琳"])
        _, first = roll(s, risk="宽裕")
        self.assertEqual((first["op"], first["name"]), ("buy", "锡人"))
        after = engine(extra + " 锡人", coins=s["coins"] - first["cost"], shop=["凯瑟琳"])
        _, second = roll(after, risk="宽裕")
        self.assertEqual((second["name"], second["promotion"]["tier"]), ("凯瑟琳", 6))
        poor = evaluate(dict(s, coins=first["cost"]), SAFE)
        self.assertFalse((poor.get("fivePlan") or {}).get("sequence"))

    def test_merge_rewards_use_actual_choices(self):
        # 限定为小股普通敌人，单测三选一，排除保命抢占经济的情形。
        wave = [dict(id="enemy_1422_lrsldr", count=2, first=0, spacing=2,
                     raw=[0, 0], route=0, source="normal")]
        for level, kit, options in [
            (4, [c.ORB, "灵巧涡轮手套"], [c.AMIYA, c.SILVER, c.M3]),
            (5, [], [c.MUSE, "逻各斯", "夕"]),
        ]:
            s = engine("凯瑟琳 凯瑟琳", level=level, worn=kit, groups=wave, shop=["凯瑟琳"])
            plan, buy = roll(s, risk="宽裕")
            self.assertEqual(buy["promotion"]["tier"], level + 1)
            choice = reward_choice(plan, buy, options)
            self.assertEqual((choice["op"], choice["name"]), ("reward", options[0]))
            self.assertEqual(reward_choice(plan, buy, options[1:])["op"], "review")

    def test_last_refresh_protects_fourth_archer(self):
        s = engine(shop=[c.ARCHER], coins=0)
        plan, _ = roll(s, risk="宽裕")
        self.assertEqual(freeze_target(plan, s, 0, ending=True)["name"], c.ARCHER)
        self.assertIsNone(freeze_target(plan, dict(s, frozen=True), 0, ending=True))


class Stacking(unittest.TestCase):
    def test_different_ranks_and_actual_trigger_caps(self):
        gold = dict(name=c.ARCHER, elite=True)
        base = c.stack_window(gold, [1, 1, 2], {}, 40)
        self.assertEqual((base["normal"], base["gold"], base["rest"], base["total"]), (7,14,6,27))
        self.assertEqual(c.stack_window(gold, [1,2], {c.AMIYA: 1}, 40)["total"], 41)
        self.assertEqual(c.stack_window(gold, [1,2], {c.M3: 1}, 40)["total"], 35)
        self.assertEqual(c.stack_window(gold, [1,2], {c.M3: 1, c.AMIYA: 1}, 40)["total"], 55)
        short = c.stack_window(gold, [1,2], {c.AMIYA: 1, c.M3: 1}, 3)
        self.assertEqual((short["normal"], short["gold"], short["amiya"], short["total"]), (3,6,6,21))

    def test_no_credit_for_unworn_transfer(self):
        for bond, helper, increase in [("灵巧", c.SILVER, 17), ("谢拉格", c.SILVER, 17),
                                       ("奥术", c.VIVI, 14)]:
            kit = [c.ORB, c.MATERIAL[bond]]
            before = Ratings(engine(inventory=kit), SAFE)
            after = Ratings(engine(worn=kit), SAFE)
            self.assertEqual(before.court["extra"][helper], 0)
            self.assertEqual(after.court["extra"][helper], increase)
            points = [after.next_copy(n)["buyScore"] for n in (c.AMIYA, helper, c.M3)]
            self.assertGreater(points[0], points[1])
            self.assertGreater(points[1], points[2])

    def test_confirmed_vivi_transfer_also_counts(self):
        s = table("空弦* 华法琳* 华法琳 渡桥 镜匠 薇薇安娜")
        self.assertEqual(Ratings(s, SAFE).court["window"]["total"], 27)
        s["roster"][-1]["extraBond"] = "精准"
        self.assertEqual(Ratings(s, SAFE).court["window"]["total"], 41)

    def test_both_missing_pieces_have_a_fallback(self):
        s = table("空弦 渡桥 卡达 镜匠 霜叶 陨星")
        result = formation_plan(s, width=2)["after"]
        self.assertEqual(result["archers"][0]["target"], 2)
        self.assertEqual(result["archers"][0]["nextRest"]["远见"], 6)
        s = table("华法琳 镜匠 陨星 卡达 霜叶 渡桥")
        result = formation_plan(s, width=2)["after"]
        self.assertIn(result["warfarin"][0][1], (3,4,5))

    def test_two_warfarins_and_medic_keep_the_center(self):
        s = table("空弦* 华法琳* 华法琳 阿米娅（医疗） 渡桥 镜匠 卡达 霜叶")
        result = formation_plan(s, width=2)["after"]
        self.assertFalse(result["unblocked"] or result["backlineFirst"])
        center = result["courtyard"]["centers"][0]
        self.assertEqual(set(center["warfarin"]), {2,3})
        self.assertEqual(center["amiya"], [4])
        self.assertEqual(center["layers"]["远见"], 41)
        self.assertFalse(result["courtyard"]["warnings"])

    def test_training_label_alone_does_not_trigger_reveal(self):
        from stronghold.combat.estimate import cases
        from stronghold.core.board import planner
        s = table("空弦* 华法琳 华法琳* 渡桥 卡达 霍尔海雅 异客 镜匠 拉普兰德",
                  round=12, level=5, types=["元素","隐匿"], layers={"灵巧":128, "远见":95})
        self.assertNotIn("reveal", formation_plan(s, width=2)["after"])
        _, kind, wave, actions = next(row for row in cases(s, planner.from_state(s)) if row[1]=="隐匿")
        s.update(kind=kind, wave=wave, groups=[
            dict(id=e, count=count, first=first, spacing=dt, raw=[x,y], route=rt, source=src)
            for e, count, first, dt, rt, y, x, src in actions])
        result = formation_plan(s, width=2)["after"]
        self.assertGreaterEqual(result["active"]["奥术"], 3)
        self.assertTrue(result["reveal"] and all(result["reveal"].values()))
        self.assertFalse(result["unblocked"] or result["backlineFirst"])

    def test_transfer_forecast_uses_directed_support(self):
        s = table("空弦* 华法琳* 华法琳 阿米娅（医疗） 渡桥 镜匠",
                  inventory=[c.ORB, c.MATERIAL["灵巧"]])
        for u, (x, y, face) in zip(s["roster"], [(3,2,"右"), (3,3,"下"), (3,1,"上"),
                                             (2,2,"右"), (4,3,"右"), (5,4,"右")]):
            u.update(pos=[x, y], facing=face)
        q = Ratings(s, SAFE)
        gains = transfer(q, q.field, orb_owned=True)
        self.assertEqual(gains["layerSources"], {"自身":6, c.WARF:21, c.AMIYA:14})
        self.assertEqual(gains["layerDelta"], 41)
        s["roster"][3]["facing"] = "左"
        q = Ratings(s, SAFE)
        self.assertEqual(transfer(q, q.field, orb_owned=True)["layerDelta"], 27)


class Transfer(unittest.TestCase):
    def test_first_orb_and_gloves(self):
        q = Ratings(engine(inventory=[c.ORB]), SAFE)
        self.assertGreater(q.next_copy(c.DOG)["buyScore"], Ratings(engine(), SAFE).next_copy(c.DOG)["buyScore"])
        self.assertEqual(gear_score("灵巧涡轮手套", q, [], 2)["buyScore"], 93)
        self.assertEqual(gear_score("奥术法阵", q, [], 1)["buyScore"], 0)
        self.assertFalse(q.court["transfer"]["ready"])
        self.assertIsNone(Ratings(engine(transferTargets={}), SAFE).court["transfer"])

    def test_three_hundred_switches_only_with_support(self):
        kit = [c.ORB, c.MATERIAL["灵巧"]]
        for peers, bond, material in [("霍尔海雅 卡达", "奥术", "奥术法阵"),
                                     ("凛御银灰 耶拉", "谢拉格", "谢拉格不融冰"),
                                     ("凯瑟琳 Miss.Christine", "维多利亚", "电流维式重锤")]:
            s = table("空弦* 华法琳 " + peers, layers={"灵巧":299}, worn=kit, inventory=[material])
            self.assertEqual(Ratings(s, SAFE).court["transfer"]["action"], "保留")
            s["layers"]["灵巧"] = 300
            q = Ratings(s, SAFE)
            self.assertEqual(q.court["transfer"]["bond"], bond)
            self.assertTrue(q.court["transfer"]["ready"])
            self.assertEqual(transfer(q, q.field, orb_owned=True)["replace"], kit[1])
            self.assertEqual(extra_bond(dict(equipment=[c.ORB,material])), bond)
        s = table("空弦* 华法琳 镜匠", layers={"灵巧":300}, worn=kit, inventory=["维式重锤"])
        self.assertIsNone(Ratings(s, SAFE).court["transfer"])

    def test_rotation_rechecks_partners_after_substitution(self):
        s = table("空弦* 华法琳 凛御银灰 耶拉 镜匠", layers={"灵巧": 301},
                  worn=[c.ORB, "灵巧涡轮手套"], inventory=["谢拉格不融冰"])
        q = Ratings(s, SAFE)
        self.assertEqual(c.recipe(q, field=q.field)["bond"], "谢拉格")
        swapped = [u for u in q.field if u["name"] != "耶拉"]
        self.assertIsNone(c.recipe(q, field=swapped))
        self.assertNotIn("target", transfer(q, swapped, orb_owned=True))
        self.assertIsNone(c.transfer_goal(q, q.field[0], field=q.field[1:]))
        self.assertTrue(q.court["transfer"]["ready"])

    def test_manual_gear_check_before_battle(self):
        s = engine(worn=["谢拉格不融冰"], inventory=[c.ORB, "灵巧涡轮手套"])
        q = Ratings(s, SAFE)
        self.assertFalse(q.court["transfer"]["ready"])
        self.assertTrue(q.court["transfer"]["verify"])
        self.assertFalse(c.recipe(q)["ready"])
        result = readiness(s, placement(s).payload["formation"])
        self.assertEqual(result.action["op"], "review")
        self.assertIn("空弦", result.action["why"])
