import json
import unittest
from copy import deepcopy

from stronghold.strategy.pith import AGI, MIR, comparison, forecast, review, timing
from stronghold.strategy.pith_formation import example


class PithPlan(unittest.TestCase):
    def test_bridge_without_revive(self):
        state = example("bridge")
        board = review(state)["formation"]
        self.assertTrue(board["ok"], board["flags"])
        self.assertEqual(board["active"]["阿戈尔"], 5)
        self.assertEqual(board["revived"], [])
        self.assertEqual(board["chains"], [[7, 2]])
        self.assertEqual(board["agility"][2], [5])
        state["layers"][AGI] = 39
        self.assertIn("克莱门莎未获灵巧", review(state)["formation"]["flags"])

    def test_cloud_timing(self):
        state = example("cloud")
        old = deepcopy(state)
        result = review(state)
        self.assertEqual(old, state)
        json.dumps(result, allow_nan=False)
        self.assertTrue(result["formation"]["ok"])
        self.assertEqual(result["formation"]["active"][MIR], 2)
        short, long = result["waves"]
        self.assertEqual(short["gain"], {AGI: 9, MIR: 9})
        self.assertEqual(long["gain"], {AGI: 16, MIR: 16})
        self.assertEqual(short["readyByRest"], {AGI: 10, MIR: 14})
        self.assertEqual(long["readyByRest"], {AGI: 9, MIR: 12})
        self.assertEqual(short["topBonus"], dict(leaders=[MIR], conditional=2))
        for seconds, extra in [(11, 0), (12, 7), (58, 7), (59, 14)]:
            self.assertEqual(forecast(state, seconds)["gain"][AGI], extra+2)

    def test_no_precredit_for_unlit_bonds_or_bench_assist(self):
        s = example()
        wave = forecast(s, 63)
        self.assertEqual(wave["gain"], {AGI: 7, MIR: 0})
        s["roster"].append(dict(name="星源"))
        self.assertEqual(forecast(s, 62)["gain"], {AGI: 4, MIR: 3})
        s["roster"][-2].pop("pos")
        self.assertEqual(forecast(s, 63)["gain"], {AGI: 0, MIR: 6})

    def test_knockout_and_duplicate_warfarin(self):
        s = example("cloud")
        self.assertEqual(forecast(s, 65, survivors=[1,4,5,6,8])["gain"][MIR], 2)
        other = dict(name="华法琳", uid=9, pos=[2, 3], facing="下")
        s["roster"][2].update(pos=[1, 3])
        s["roster"].append(other)
        self.assertEqual(forecast(s, 65)["gain"][MIR], 16)
        other["elite"] = True
        self.assertEqual(forecast(s, 65)["gain"][MIR], 20)
        self.assertEqual(forecast(dict(s, round=14), 65)["gain"][MIR], 2)

    def test_wave_cap_and_observed_casts(self):
        s = example("cloud")
        s["round"] = 5
        self.assertEqual(forecast(s, 80)["seconds"], 55)
        self.assertEqual(forecast(s, 80)["gain"][AGI], 9)
        s["roster"][6]["casts"] = 0
        self.assertEqual(forecast(s, 80)["gain"][AGI], 2)

    def test_pallas_rest_and_next_rest(self):
        s = dict(round=12, roster=[dict(name="帕拉斯", pos=[2, 1], facing="右"),
                                   dict(name="云迹", pos=[3, 1]),
                                   dict(name="空弦", pos=[4, 1], facing="左"),
                                   dict(name="星源")])
        phases = forecast(s, 0)["phases"]
        self.assertEqual(phases["restEnd"], {AGI: 18, MIR: 9})
        self.assertEqual(phases["nextRest"], {AGI: 3, MIR: 3})
        self.assertFalse(forecast(dict(s, round=15), 0)["phases"]["nextRest"])

    def test_timing(self):
        self.assertEqual(timing(), dict(skill=3, ammo=10, firstSeconds=31))
        self.assertEqual(timing(True)["firstSeconds"], 17)
        self.assertEqual(timing(shared=4, ration=3)["firstSeconds"], 16)
        self.assertEqual(timing(True, shared=4, ration=6)["firstSeconds"], 0)

    def test_bp_sensitivity(self):
        rows = comparison((12,))
        chances = [row["budgets"][0]["alreadySix"]["direct"] for row in rows]
        self.assertEqual(chances, sorted(chances))
        self.assertAlmostEqual(chances[-1], 0.71894, places=5)
        self.assertLess(chances[-2], 0.27)
        self.assertNotIn("waves", review(dict(roster=[], round=1)))
