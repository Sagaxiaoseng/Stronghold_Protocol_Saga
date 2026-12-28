"""Pith 阿戈尔左侧站位核对。"""
import json
import unittest
from copy import deepcopy

from stronghold.strategy.pith_formation import audit, example, _marks


class PithFormation(unittest.TestCase):
    def test_mid_recurse_then_hit(self):
        s = example("mid")
        old = deepcopy(s)
        result = audit(s)
        self.assertEqual(s,old)
        json.dumps(result,allow_nan=False)
        self.assertTrue(result["ok"],result["flags"])
        self.assertEqual(result["active"]["阿戈尔"],3)
        self.assertAlmostEqual(result["units"][1]["atk"],354*1.2+846+352)
        self.assertEqual(result["units"][1]["block"],3)
        self.assertEqual(result["units"][1]["defense"],88)
        self.assertAlmostEqual(result["units"][1]["hp"],855*1.67)
        self.assertEqual(result["gainedAegir"],4)
        self.assertEqual(result["chains"],[[3,2],[3,2,1]])
        self.assertEqual([v["target"] for v in result["events"]],[3,2])
        self.assertFalse(result["revived"])
        self.assertEqual(result["coverage"][1]["lanes"],{"上":True,"下":True})
        self.assertTrue(result["coverage"][1]["air"][0])

    def test_personal_bonus_is_not_inherited_or_multiplied_twice(self):
        s = example("mid")
        s["roster"][0]["elite"] = True
        row = audit(s)["units"][1]
        self.assertAlmostEqual(row["atk"],(416+23)*1.4+846+352)
        self.assertAlmostEqual(row["hp"],(1062+90)*1.87)
        s["roster"][0].update(facing="右",currentAtk=800,currentHp=2500)
        s["roster"][1]["facing"]="下"
        s["pithFood"]=[1]
        rows = audit(s)["units"]
        self.assertEqual(rows[1]["atkBefore"],800)
        self.assertEqual(rows[1]["hpBefore"],2500)
        self.assertEqual(rows[2]["extraAtk"],416+23)

    def test_manual_combat_stacking(self):
        self.assertEqual(audit(dict(example("late"),combatStacks=True))["gainedAegir"],9)
        self.assertEqual(audit(dict(example("mid"),combatStacks=False))["gainedAegir"],0)

    def test_same_target_can_survive_first_mark(self):
        s = example("mid")
        s["roster"][2].update(currentHp=5000,currentDef=500)
        a = audit(s)
        hits = [v for v in a["events"] if v["target"]==3]
        self.assertEqual([v["damage"] for v in hits],[4500,4500])
        self.assertEqual([v["knockout"] for v in hits],[False,True])
        self.assertEqual(a["gainedAegir"],4)

    def test_mutual_and_loops(self):
        self.assertEqual(_marks([2,1],{1,2},{1:2,2:1}),{2:[1]})
        marks = _marks([1,2,3,4],{1,2,3,4},{1:2,2:3,3:4,4:1})
        self.assertEqual(marks[1],[2,3,4])
        for i,food in marks.items():
            self.assertNotIn(i,food)
            self.assertEqual(len(food),len(set(food)))
            self.assertTrue(all(i not in marks.get(j,()) for j in food))

    def test_late_current_skills_and_coverage(self):
        a = audit(example("late"))
        self.assertTrue(a["ok"],a["flags"])
        self.assertEqual([a["active"][b] for b in ("阿戈尔","灵巧","聚合","助力")],[6,2,2,2])
        self.assertEqual(a["revived"],[5])
        self.assertEqual(a["revivesLeft"],2)
        self.assertEqual(a["gainedAegir"],0)
        self.assertEqual([a["units"][i]["skill"] for i in [2,3]],[3,2])
        self.assertEqual(a["units"][2]["atk"],763+1317)
        self.assertGreater(a["units"][7]["hp"],0)
        self.assertEqual(a["coverage"][2]["skadi"],[3])
        self.assertTrue(all(a["agility"][i] and a["coverage"][i]["boss"] for i in (1,2)))

    def test_diagonal_only_after_40(self):
        s = example("late")
        s["roster"][4].update(pos=[2,4],facing="上")
        s["roster"][3].update(pos=[4,4],facing="右")
        s["roster"][0].update(pos=[4,1],facing="右")
        s["layers"]["灵巧"]=39
        self.assertFalse(audit(s)["agility"][2])
        s["layers"]["灵巧"]=40
        self.assertEqual(audit(s)["agility"][2],[4])

    def test_disallow_food_and_protect_lanes(self):
        s = example("mid")
        s["pithFood"]=[2]
        self.assertTrue(any("未授权吞噬" in f for f in audit(s)["flags"]))
        s["roster"][1]["facing"]="上"
        a = audit(s)
        self.assertFalse(a["ok"])
        self.assertTrue(any("上路" in f for f in a["flags"]))
        s = example("mid")
        s["airPaths"]=[[[7,1]]]
        self.assertFalse(audit(s)["ok"])

    def test_illegal_tile_and_wrong_operator(self):
        for change in [dict(pos=[4,2]),dict(pos=[2,3]),dict(name="Pith")]:
            s = example()
            s["roster"][0].update(change)
            with self.assertRaises(ValueError):
                audit(s)
