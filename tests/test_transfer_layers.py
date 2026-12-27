"""N18 转职收益。只算新增盟约，区分固定特质和受益者的所属盟约。"""
import unittest
from copy import deepcopy

from stronghold.market.offer_value import transfer_purchase
from stronghold.strategy.lineup_value import transfer, transfer_layers
from stronghold.strategy.operator_traits import estimate, REFERENCE
from stronghold.strategy.ratings import Ratings
from tests.test_economy import SAFE
from tests.test_focus import team


def situation(**changes):
    opts = dict(round=13, events={"stuns": 9}, inventory=["变形同构体"],
                transferTargets={"空弦": "奥术", "鸿雪": "奥术"},
                waveSeconds=65, bondGoals={"奥术": 300})
    s = team("鸿雪* 华法琳* 空弦 佩佩 霍尔海雅 异客 妮芙", **{**opts, **changes})
    for u in s["roster"]:
        u["facing"] = "右"
    return s


class TransferLayers(unittest.TestCase):
    def test_named_and_personal_traits(self):
        active = {"精准": 4, "奥术": 3, "萨尔贡": 3, "灵巧": 2}
        before = estimate("鸿雪", True, active, REFERENCE, [])
        after = estimate("鸿雪", True, active, dict(REFERENCE, extraBond="奥术"), [])
        self.assertEqual(before["gain"], {"精准": 32, "萨尔贡": 32})
        self.assertEqual(after["gain"], before["gain"])
        ctx = dict(REFERENCE, extraBond="精准")
        self.assertNotIn("精准", estimate("卡达", False, active, ctx, [])["gain"])
        ctx = dict(REFERENCE, extraBond="灵巧")
        self.assertEqual(estimate("霍尔海雅", True, active, ctx, [])["gain"]["灵巧"], 16)

    def test_equipment_and_orb_agree_without_changing_state(self):
        s = situation()
        original = deepcopy(s)
        buy = transfer_purchase("奥术法阵", Ratings(s, SAFE))
        q = Ratings(situation(inventory=["奥术法阵"]), SAFE)
        for opt in [buy, transfer(q, q.field)]:
            self.assertEqual(opt["target"], "空弦")
            self.assertEqual(opt["layerSources"], {"自身": 3, "华法琳": 14, "佩佩": 9})
            self.assertEqual(opt["layerDelta"], 26)
            self.assertTrue(opt["unlock"])
        self.assertEqual(s, original)

    def test_no_credit_without_triggers_or_valid_direction(self):
        s = situation(events={})
        s["roster"][1]["facing"] = "左"
        q = Ratings(s, SAFE)
        self.assertEqual(transfer_layers(q, q.field, q.field[2], "奥术"), {"自身": 3})
        self.assertEqual(transfer_layers(q, q.field, q.field[0], "奥术"), {"华法琳": 14})
        s["roster"][3]["facing"] = "左"
        s["events"]["stuns"] = 9
        q = Ratings(s, SAFE)
        self.assertEqual(transfer_layers(q, q.field, q.field[2], "奥术"), {"自身": 3})

    def test_no_retroactive_or_inactive_layers(self):
        q = Ratings(situation(), SAFE)
        u = q.field[2]
        for b in ("炎", "精准", "协防干员"):
            self.assertEqual(transfer_layers(q, q.field, u, b), {})
        self.assertEqual(transfer_layers(q, q.field[:2], u, "奥术"), {})
        s = situation(inventory=[])
        self.assertEqual(transfer_purchase("奥术法阵", Ratings(s, SAFE))["layerDelta"], 0)
        self.assertIsNone(transfer_purchase("奥术法阵", Ratings(situation(transferTargets={}), SAFE)))

    def test_rest_and_receiver_cap(self):
        q = Ratings(situation(round=15), SAFE)
        self.assertNotIn("自身", transfer_layers(q, q.field, q.field[2], "奥术"))
        q = Ratings(situation(events={"stuns": 16}, waveSeconds=75), SAFE)
        # Mon3tr 在空弦右上，华法琳距离两格。
        field = [*q.field, dict(name="Mon3tr", pos=[4, 2])]
        self.assertEqual(transfer_layers(q, field, q.field[2], "奥术"),
                         {"自身": 3, "华法琳": 19, "佩佩": 12})

    def test_only_one_warfarin_per_grade(self):
        q = Ratings(situation(events={}), SAFE)
        other = dict(name="华法琳", pos=[3, 2], facing="下", elite=True)
        field = [*q.field, other]
        self.assertEqual(transfer_layers(q, field, q.field[2], "奥术")["华法琳"], 14)
        other["elite"] = False
        self.assertEqual(transfer_layers(q, field, q.field[2], "奥术")["华法琳"], 21)
