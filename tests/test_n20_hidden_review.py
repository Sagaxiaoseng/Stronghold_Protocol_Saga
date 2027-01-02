"""单人 20 气流图回归。保留必要的局面输入，测试不读本地实战截图，不发送游戏操作。"""
from copy import deepcopy
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from stronghold.autonomous.controller import choose, placement
from stronghold.autonomous.decision import local_order
from stronghold.autonomous.game_state import GameState, counters, lock_matches
from stronghold.live.placement import range_direction
from stronghold.live.roll_runner import refine
from stronghold.live.watch import _battle_life
from stronghold.market.auto_purchase import space_options
from stronghold.market.roll_policy import prepare, purchase_state
from stronghold.strategy.move_plan import NoDirectRoute, shortest, space_ok
from tests.test_autonomous import double, initial, unit, view
from tests.test_n20_double_review import field, frame, shop_game


def gas(**kw):
    s = initial(map="m05", boss="boss_13", hidden="boss_8", previousRoute="炎灵巧",
                types=["飞行", "频次"], bans=["叙拉古", "维多利亚", "乌萨斯", "阿戈尔", "莱塔尼亚",
                                         "迅捷", "远见", "不屈", "聚合", "奥术"])
    s.update(kw)
    return s


def shop(s, cards):
    game, obs = shop_game(s, cards)
    return choose(game, double(obs))


def before_cloud():
    s = gas(round=3, level=2, life=23, coins=2, hires=0, free=0, upgradeCost=8,
            layers={"谢拉格": 4, "精准": 4, "灵巧": 2},
            extras={"3": ["enemyeffect_18_3"], "4": ["enemyeffect_18_3"]},
            roster=[
                field("卡达", 2, 3, 2), field("陨星", 4, 2, 1), field("艾丝黛尔", 5, 1, 1),
                field("镜匠", 1, 5, 3, elite=True), field("雪猎", 6, 2, 2),
            ])
    return s, ["精打细算玩偶", "星源", "泡泡", "承曦格雷伊", "云迹"]


def locked_shop():
    s = gas(round=4, level=2, life=23, coins=8, hires=0, free=0, upgradeCost=7,
            layers={"谢拉格": 4, "精准": 4, "灵巧": 9},
            extras={"3": ["enemyeffect_18_3"], "4": ["enemyeffect_18_3"]},
            lockIntent={"round": 3, "name": "星源", "slot": 2, "store": ["精打细算玩偶", "星源", "泡泡", "承曦格雷伊", "-"]},
            roster=[
                field("卡达", 2, 5, 4, "下"), field("陨星", 4, 2, 1), field("艾丝黛尔", 5, 1, 1),
                field("镜匠", 1, 5, 2, elite=True), field("云迹", 7, 5, 3, "下"),
            ])
    return s, ["精打细算玩偶", "星源", "泡泡", "承曦格雷伊", "哈洛德"]


def wind_on_bench():
    s = gas(round=8, level=3, life=23, coins=3, hires=3, free=1, upgradeCost=8,
            layers={"谢拉格": 4, "精准": 4, "灵巧": 57, "炎": 2, "坚守": 2, "奇迹": 14},
            extras={"3": ["enemyeffect_18_3"], "4": ["enemyeffect_18_3"]},
            roster=[
                field("卡达", 2, 2, 3, "下"), field("陨星", 4, 2, 1), unit("艾丝黛尔", 5, 8),
                field("镜匠", 1, 5, 2, elite=True), field("云迹", 7, 5, 3, "下"), field("拜松", 9, 3, 2),
                field("云迹", 11, 3, 3, "下"), field("星源", 13, 1, 1), unit("风絮", 14, 9), unit("青枳", 15, 7),
                field("镜匠", 8, 3, 1, elite=True), unit("余", 16, 10),
            ])
    return s, ["多功能补剂", "截云", "截云", "至简", "瑕光"]


def two_winds():
    s = gas(round=9, level=3, life=22, coins=0, hires=6, free=0, upgradeCost=7,
            layers={"谢拉格": 4, "精准": 4, "灵巧": 69, "炎": 11, "坚守": 2, "奇迹": 19},
            extras={"3": ["enemyeffect_18_3"], "4": ["enemyeffect_18_3"], "9": ["enemyeffect_b_3"]},
            roster=[
                field("卡达", 2, 2, 3, "下"), field("陨星", 4, 2, 1), unit("艾丝黛尔", 5, 8),
                field("镜匠", 1, 5, 2, elite=True), field("云迹", 7, 5, 3, "下"), field("拜松", 9, 3, 2),
                unit("云迹", 11, 9), field("星源", 13, 1, 1), field("风絮", 14, 3, 3, "下"), unit("青枳", 15, 7),
                unit("镜匠", 8, 10, elite=True), field("余", 16, 3, 1), unit("艾丝黛尔", 17, 6),
                unit("风絮", 18, 5), unit("灰喉", 21, 4), unit("霜叶", 22, 3), unit("罗比菈塔", 23, 2),
            ])
    return s


def seventh_hire():
    s = gas(round=11, level=4, life=21, coins=5, hires=6, free=0, upgradeCost=11,
            layers={"谢拉格": 4, "精准": 4, "灵巧": 97, "炎": 55, "坚守": 8, "奇迹": 35},
            extras={"3": ["enemyeffect_18_3"], "4": ["enemyeffect_18_3"], "9": ["enemyeffect_b_3"]},
            inventory=["变形同构体"],
            roster=[
                field("卡达", 2, 2, 3, "下"), field("陨星", 4, 2, 1), unit("镜匠", 1, 8, elite=True),
                field("云迹", 7, 5, 3, "下"), field("拜松", 9, 3, 2, elite=True), unit("云迹", 11, 9),
                unit("星源", 13, 1), unit("镜匠", 8, 10, elite=True), field("余", 16, 3, 1),
                field("风絮", 18, 4, 4, "下", elite=True), unit("陨星", 26, 4), field("赤刃明霄陈", 27, 5, 2, "下"),
                field("赤刃明霄陈", 28, 4, 3), unit("角峰", 30, 7), unit("艾丝黛尔", 17, 6, elite=True),
                unit("塞雷娅", 31, 5),
            ])
    return s, ["阿戈尔重刃", "瑕光", "海沫", "瑕光", "卡涅利安", "至简"]


def first_qiubai():
    s = gas(round=13, level=4, life=19, coins=7, hires=2, free=0, upgradeCost=9,
            layers={"谢拉格": 6, "精准": 4, "灵巧": 124, "炎": 177, "坚守": 12, "奇迹": 51, "远见": 6},
            extras={"3": ["enemyeffect_18_3"], "4": ["enemyeffect_18_3"], "9": ["enemyeffect_b_3"]},
            inventory=["变形同构体"],
            roster=[
                field("陨星", 4, 3, 3, elite=True), unit("镜匠", 1, 8, elite=True), field("云迹", 7, 5, 3, "下"),
                field("拜松", 9, 3, 2, elite=True), unit("云迹", 11, 9), unit("星源", 13, 1),
                unit("镜匠", 8, 10, elite=True), unit("余", 16, 6), field("风絮", 18, 4, 4, "下", elite=True),
                dict(field("赤刃明霄陈", 27, 5, 2, "下"), equipment=["萨尔贡浓茶"]), field("赤刃明霄陈", 28, 4, 3),
                field("塞雷娅", 31, 3, 4), unit("黍", 34, 4), unit("华法琳", 36, 5), field("异客", 37, 2, 3),
                unit("空弦", 38, 2), unit("风絮", 39, 7),
            ])
    return s, ["卫戍推荐信", "拜松", "哈洛德", "山", "山", "仇白"]


def stacking():
    s = gas(round=13, level=4, life=19, coins=0, hires=5, free=0, upgradeCost=9,
            layers={"谢拉格": 6, "精准": 4, "灵巧": 130, "炎": 185, "坚守": 14, "奇迹": 51, "远见": 6},
            extras={"3": ["enemyeffect_18_3"], "4": ["enemyeffect_18_3"], "9": ["enemyeffect_b_3"]},
            inventory=["变形同构体"],
            roster=[
                field("陨星", 4, 3, 3, elite=True), unit("镜匠", 1, 8, elite=True), field("云迹", 7, 5, 3, "下"),
                field("拜松", 9, 3, 2, elite=True), unit("星源", 13, 1), unit("镜匠", 8, 10, elite=True),
                unit("余", 16, 6), field("风絮", 18, 4, 4, "下", elite=True),
                dict(field("赤刃明霄陈", 27, 5, 2, "下"), equipment=["萨尔贡浓茶"]), field("赤刃明霄陈", 28, 4, 3),
                field("塞雷娅", 31, 3, 4), unit("黍", 34, 4), unit("华法琳", 36, 5), field("异客", 37, 2, 3),
                unit("风絮", 39, 7), unit("仇白", 40, 3), unit("拜松", 41, 9), unit("华法琳", 42, 2),
            ])
    return s


def full_deck():
    s = gas(round=14, level=4, life=19, coins=3, hires=6, free=1, upgradeCost=8,
            layers={"谢拉格": 6, "精准": 4, "灵巧": 136, "炎": 241, "坚守": 14, "奇迹": 53, "远见": 6},
            extras={"3": ["enemyeffect_18_3"], "4": ["enemyeffect_18_3"], "9": ["enemyeffect_b_3"]},
            inventory=["变形同构体"],
            roster=[
                field("陨星", 4, 3, 3, elite=True), unit("镜匠", 1, 8, elite=True), unit("云迹", 7, 3),
                unit("拜松", 9, 7, elite=True), unit("星源", 13, 1), unit("余", 16, 6),
                field("风絮", 18, 4, 4, "下", elite=True),
                dict(field("赤刃明霄陈", 27, 5, 3, "下"), equipment=["萨尔贡浓茶"]), field("赤刃明霄陈", 28, 4, 3),
                field("塞雷娅", 31, 3, 4), unit("黍", 34, 4), unit("华法琳", 36, 9, elite=True),
                field("异客", 37, 2, 3), field("风絮", 39, 3, 2), field("仇白", 40, 5, 4, "下"),
                unit("截云", 44, 10), unit("老鲤", 45, 5), unit("空弦", 46, 2),
            ])
    return s, ["叙拉古正装", "卡达", "淬羽赫默", "-", "罗比菈塔", "杰克"]


def hidden_core():
    s = gas(round=15, level=4, life=19, coins=0, hires=4, free=0, upgradeCost=7,
            layers={"谢拉格": 6, "精准": 6, "灵巧": 155, "炎": 337, "坚守": 14, "奇迹": 53, "远见": 7, "聚合": 81},
            extras={"3": ["enemyeffect_18_3"], "4": ["enemyeffect_18_3"], "9": ["enemyeffect_b_3"]},
            inventory=["变形同构体"],
            roster=[
                field("陨星", 4, 2, 3, elite=True), unit("镜匠", 1, 8, elite=True),
                unit("拜松", 9, 7, elite=True), unit("星源", 13, 1), unit("余", 16, 6),
                field("风絮", 18, 4, 4, "下", elite=True),
                dict(field("赤刃明霄陈", 27, 5, 3, "下"), equipment=["萨尔贡浓茶"]),
                dict(field("赤刃明霄陈", 28, 5, 4, "下"), equipment=["迅捷作战粮"]), field("塞雷娅", 31, 3, 4),
                unit("黍", 34, 4), field("华法琳", 36, 3, 3, elite=True), unit("异客", 37, 9),
                field("风絮", 39, 3, 2), field("仇白", 40, 4, 3), unit("老鲤", 45, 5), unit("空弦", 46, 2),
                unit("杰克", 48, 3), unit("夜莺", 49, 10),
            ])
    return s


class ShopReplay(TestCase):
    def test_before_close_suggest_funding_and_do_not_sell(self):
        s, cards = before_cloud()
        before = deepcopy(s)
        decision = shop(s, cards)
        self.assertEqual((decision.action["op"], decision.action["category"]), ("review", "funds"))
        proposal = decision.action["proposal"]
        self.assertEqual((proposal["uid"], proposal["sell"], proposal["buy"]), (6, "雪猎", "云迹"))
        self.assertEqual(s, before)
        self.assertFalse(decision.payload)

    def test_only_empty_slot_can_change_on_transition(self):
        s, cards = locked_shop()
        intent = s["lockIntent"]
        self.assertTrue(lock_matches(intent, 4, frame(s, cards)["store"]))
        self.assertFalse(lock_matches(intent, 3, frame(s, cards)["store"]))
        self.assertFalse(lock_matches(intent, 5, frame(s, cards)["store"]))
        for i in (1, 3):
            changed = cards[:]
            changed[i] = "霜叶"
            self.assertFalse(lock_matches(intent, 4, frame(s, changed)["store"]))
        pick = shop(s, cards).action
        self.assertEqual((pick["op"], pick["name"]), ("buy", "星源"))
        self.assertIn("上轮锁定", pick["why"])

    def test_wind_on_bench_needs_deployable_third_yan(self):
        s, cards = wind_on_bench()
        pick = shop(s, cards)
        self.assertEqual((pick.action["op"], pick.action["name"], pick.action["cycle"]),
                         ("buy", "至简", True))
        quote = pick.payload["card"]["hireTrade"]
        self.assertIn("炎", quote["ifDeployed"])
        self.assertFalse(quote.get("gain"))
        s["roster"] = [u for u in s["roster"] if u["name"] != "余"]
        self.assertNotEqual(shop(s, cards).action.get("name"), "至简")

    def test_cheap_hire_can_beat_roll(self):
        s, cards = seventh_hire()
        pick = shop(s, cards)
        self.assertEqual((pick.action["op"], pick.action["name"]), ("buy", "至简"))
        self.assertFalse(pick.action.get("cycle"))
        self.assertTrue(pick.payload["card"]["hireTrade"]["hold"])

    def test_keep_first_carry_no_prepayment_of_refund(self):
        s, cards = first_qiubai()
        game, obs = shop_game(s, cards)
        d = choose(game, double(obs))
        self.assertEqual((d.action["op"], d.action["name"]), ("buy", "仇白"))
        self.assertFalse(d.action.get("cycle"))
        card = d.payload["card"]
        self.assertEqual(card["hireTrade"]["net"], 3)
        self.assertTrue(card["retainHire"])
        plan = prepare(game.data, d.payload["order"])
        after = frame(dict(game.data, coins=4), cards[:-1] + ["-"])
        with self.assertRaises(ValueError):
            purchase_state(game.data, plan, card, dict(after, coins=5), slot=3, cycled=True)
        updated, _ = purchase_state(game.data, plan, card, after, slot=3)
        self.assertEqual((updated["coins"], updated["hires"]), (4, 3))
        self.assertEqual([updated["layers"][b] - s["layers"][b] for b in ("炎","灵巧")], [6, 6])
        self.assertEqual(updated["roster"][-1]["name"], "仇白")

    def test_full_bench_charges_loss_before_review(self):
        s, cards = full_deck()
        d = shop(s, cards)
        self.assertEqual((d.action["op"], d.action["cost"]), ("roll", 0))
        other = next(c for c in d.candidates if c.get("name") == "卡达")
        self.assertLess(other["net"], d.action["net"])
        self.assertIn("腾位", other["why"])
        self.assertIn("check", other)


class PlacementReplay(TestCase):
    def checked(self, s):
        before = deepcopy(s)
        plan = placement(GameState.start(s).data)
        self.assertEqual(plan.action["op"], "place", plan.action)
        f = plan.payload["formation"]
        self.assertTrue(space_ok(s["roster"], f["steps"]))
        self.assertEqual(s, before)
        self.assertEqual(len({tuple(u[2:4]) for u in f["units"]}), 8)
        return f

    def test_both_regular_winds_gain(self):
        f = self.checked(two_winds())
        self.assertEqual(sum(u[1] == "风絮" for u in f["units"]), 2)
        self.assertEqual(f["windSettlement"]["total"], {"炎": 24})

    def test_align_warfarin_without_losing_copy(self):
        f = self.checked(stacking())
        self.assertTrue(any(src in (36, 42) and dst == 40 and gain == 7
                            for src, dst, gain in f["warfarin"]))
        self.assertTrue(any(a == 31 and b == 18 for a, b, _ in f["copies"]))
        self.assertEqual(f["windSettlement"]["total"], {"炎": 50, "聚合": 50})
        self.assertEqual(sum(u[1] == "赤刃明霄陈" for u in f["units"]), 2)
        self.assertNotIn("异客", [u[1] for u in f["units"]])

    def test_hidden_core_last_healer_protected_and_actual_coverage(self):
        s = hidden_core()
        plan = prepare(s, local_order(s, counters()))
        choices = space_options(plan)
        self.assertTrue(choices)
        self.assertIn("夜莺", plan["saleBook"]["protect"])
        self.assertNotIn("夜莺", {c["name"] for c in choices})
        f = self.checked(s)
        self.assertIn("夜莺", {u[1] for u in f["units"]})
        survival = f["survival"]
        self.assertEqual(survival["shelterPct"], 22.76)
        self.assertEqual(set(survival["sheltered"]), {u[0] for u in f["units"]})
        self.assertTrue(survival["spikes"])
        self.assertFalse(any(row["allMedics"] for row in survival["spikes"]))
        self.assertEqual(len(f["finishers"]), 2)
        self.assertTrue(all(z["hit"] and z["agile"] for z in f["finishers"]))

    def test_same_budget_hidden_core_spreads_both_chens(self):
        # 改卖空弦，保留夜莺。保持收尾八次招募和两件已装备的物品。
        s = hidden_core()
        s["hires"] = 8
        s["roster"] = [u for u in s["roster"] if u.get("pos") or u["name"] == "夜莺"]
        s["roster"].append(unit("陨星", 51, 3))
        for u in s["roster"]:
            if u["uid"] == 18:
                u["equipment"] = ["护盾无人机"]
            if u["uid"] == 27:
                u["equipment"].append("汲取者之喙")
        f = self.checked(s)
        self.assertEqual(f["windSettlement"]["total"], {"炎":64, "聚合":64})
        self.assertEqual(f["survival"]["shelterPct"], 26.6)
        self.assertEqual(len(f["survival"]["sheltered"]), 8)
        self.assertEqual(len(f["finishers"]), 2)
        self.assertTrue(all(c["hit"] and c["agile"] for c in f["finishers"]))
        self.assertTrue(all(not r["allMedics"] and not {27, 28} <= set(r["cores"])
                            for r in f["survival"]["spikes"]))

    def test_replacement_can_release_incompatible_tile(self):
        class Board:
            @staticmethod
            def legal(u, pos):
                return u["uid"] != 1 or pos == (1, 1)

        roster = [field("拜松", 1, 1, 1), field("陨星", 2, 2, 1), unit("云迹", 3)]
        target = [field("陨星", 2, 1, 1), field("云迹", 3, 3, 1, "下")]
        steps = shortest(Board(), roster, target, limit=2)
        self.assertEqual(steps[0]["op"], "replace")
        self.assertEqual((steps[0]["uid"], steps[0]["other"], steps[0]["facing"]), (3, 1, "下"))
        self.assertTrue(space_ok(roster, steps, reserved=9))
        roster[0]["fixed"] = True
        with self.assertRaises(NoDirectRoute):
            shortest(Board(), roster, target, limit=2)
        with self.assertRaisesRegex(ValueError, "不合法"):
            shortest(Board(), roster, [target[0], target[0]])


class GuardReplay(TestCase):
    @patch("stronghold.live.reward_vision.reward_state", return_value="shop")
    def test_name_repair_requires_every_bond(self, screen):
        img = np.zeros((720, 1152, 3), dtype=np.uint8)

        def attempt(raw, readings):
            item = dict(kind="operator", slot=5, raw=raw, score=.99, name=None)
            obs = dict(screen="shop", level=4, store=[{"kind":"empty"} for _ in range(4)]+[item],
                       issues=["商店第 5 格未确认", "余额待确认"])
            reader = Mock()
            reader.line.side_effect = [(raw, .99)] * 6 + [(x, .99) for x in readings]
            refine(reader, img, obs)
            return item, obs["issues"]

        c, issues = attempt("摆渡入", ["摆渡","不屈","坚守"])
        self.assertEqual((c["name"], c["bondVerified"], issues), ("摆渡人",True,["余额待确认"]))
        c, _ = attempt("承曦格伊", ["承曦","灵巧","精准"])
        self.assertEqual(c["name"], "承曦格雷伊")
        c, issues = attempt("摆渡入", ["摆渡","不屈","精准"])
        self.assertIsNone(c["name"])
        self.assertEqual(len(issues), 2)
        screen.return_value = "reward"
        c, _ = attempt("摆渡入", ["摆渡","不屈","坚守"])
        self.assertIsNone(c["name"])

    def test_health_on_hidden_banner(self):
        img = np.zeros((720, 1152, 3), dtype=np.uint8)
        reader = Mock()
        reader.line.return_value = ("19", .99)
        self.assertIsNone(_battle_life(reader, img, {}, 15))
        reader.line.assert_not_called()
        img[16:39,708:723] = (240,200,20)
        for life in (None, 1, 19):
            self.assertEqual(_battle_life(reader, img, {"life":life}, 15), 19)
        self.assertEqual(_battle_life(reader, img, {"life":2}, 14), 2)

    @patch("stronghold.live.placement.in_detail", return_value=True)
    def test_lappland_range_when_second_tile_is_hidden(self, _):
        img = np.zeros((720, 1152, 3), dtype=np.uint8)
        def stripe(i, j):
            x, y = 576 + 88*i, 437 - 71*j
            patch = img[y-26:y+26, x-29:x+29]
            yy, xx = np.indices(patch.shape[:2])
            patch[(xx+yy)%36 < 18] = (15,150,248)
        for p in [(-1,0), (1,0), (-1,-1)]:
            stripe(*p)
        self.assertIsNone(range_direction(img, "拉普兰德"))
        stripe(0,-3)
        self.assertIsNone(range_direction(img, "拉普兰德"))
        stripe(0,-1)
        self.assertEqual(range_direction(img, "拉普兰德"), "下")
        stripe(0,2)
        self.assertIsNone(range_direction(img, "拉普兰德"))

    @patch("stronghold.live.placement.in_detail", return_value=True)
    def test_cloud_needs_near_and_far_stripes(self, _):
        img = np.zeros((720, 1152, 3), dtype=np.uint8)
        y, x = np.indices(img.shape[:2])
        def stripe(x1,y1,x2,y2):
            img[(x>=x1)&(x<x2)&(y>=y1)&(y<y2)&((x+y)%36<18)] = (15,150,248)
        stripe(533,483,618,545)
        self.assertIsNone(range_direction(img, "云迹"))
        img[610:636,532:616] = (15,150,248)
        self.assertIsNone(range_direction(img, "云迹"))
        img[610:636,532:616] = 0
        stripe(532,610,616,636)
        self.assertEqual(range_direction(img, "云迹"), "下")
        stripe(722,410,780,463)
        self.assertIsNone(range_direction(img, "云迹"))

    @patch("stronghold.live.placement.in_detail", return_value=True)
    def test_occluded_single_tile_with_two_tones(self, _):
        img = np.zeros((720, 1152, 3), dtype=np.uint8)
        def flank(a, b):
            img[a:b,589:616] = (94, 164, 222)
            y, x = np.indices((b-a, 27))
            img[a:b,589:616][(x+y)%36<18] = (16, 146, 240)
        flank(330, 396)
        self.assertEqual(range_direction(img, "艾丝黛尔"), "上")
        self.assertIsNone(range_direction(img, "余"))
        flank(474, 540)
        self.assertIsNone(range_direction(img, "艾丝黛尔"))
