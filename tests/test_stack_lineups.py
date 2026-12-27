"""站位收益按实际出场的干员编号结算，区分休整末、战斗和下次休整。"""
import unittest

from stronghold.strategy.end_turn import formation_plan
from stronghold.strategy.operator_traits import estimate, trait_sale
from tests.test_market_guards import state


def setup(names, **changes):
    return state(names, round=8, map="m09", layers={}, waveSeconds=40, **changes)


def plan(s):
    return formation_plan(s, width=2, passes=1)


class StackLineups(unittest.TestCase):
    def test_two_elite_archers_face_each_other_until_final_round(self):
        s=setup("空弦* 空弦* 寒檀 灰喉 角峰 拉普兰德")
        p=plan(s)
        rows=p["after"]["archers"]
        self.assertEqual({row["uid"]:row["target"] for row in rows},{1:2,2:1})
        self.assertEqual(p["after"]["active"]["精准"],2)
        self.assertTrue(all(row["nextRest"]=={"精准":12,"远见":12} for row in rows))
        self.assertFalse(plan(dict(s, round=15))["after"]["archers"])

    def test_two_elite_alchemists_one_confirmed_price(self):
        s=setup("旅骨* 旅骨* 海沫* 温蒂 流明")
        target=s["roster"][2]
        target["sellPrice"]=8
        p=plan(s)
        rows=p["after"]["alchemy"]
        self.assertEqual({row["uid"]:row["target"] for row in rows},{1:3,2:3})
        self.assertEqual(p["after"]["active"]["伊比利亚"],4)
        expected=estimate("旅骨",True,{"伊比利亚":4},{"waveSeconds":40},[target])["gain"]
        self.assertEqual(expected,{"伊比利亚":18})
        self.assertEqual([row["restEnd"] for row in rows],[expected,expected])
        other=setup("旅骨* 旅骨* 海沫* 温蒂 流明 灰喉 卡达")
        other["roster"][2]["sellPrice"]=8
        self.assertEqual([row["restEnd"] for row in plan(other)["after"]["alchemy"]],
                         [{"伊比利亚":18,"精准":2,"灵巧":16}]*2)
        target["benchOnly"]=True
        rows=plan(s)["after"]["alchemy"]
        self.assertTrue(all(row["target"]!=3 and row["restEnd"]["伊比利亚"]<=4 for row in rows))

    def test_no_automatic_max_price_or_extra_member(self):
        self.assertEqual(trait_sale({"name":"海沫","elite":True}),1)
        self.assertEqual(trait_sale({"name":"海沫","sellPrice":8}),1)
        self.assertEqual(trait_sale({"name":"海沫","sellPrice":4}),4)
        s=setup("旅骨* 旅骨* 海沫*")
        s["roster"][2]["sellPrice"]=8
        report=plan(s)["after"]
        self.assertNotIn("伊比利亚",report["active"])
        self.assertEqual([row["restEnd"] for row in report["alchemy"]],[{},{}])

    def test_each_caster_needs_its_own_reachable_enemies(self):
        s=setup("霍尔海雅* 霍尔海雅* 空弦* 艾雅法拉 角峰 镜匠")
        rows=plan(s)["after"]["casters"]
        self.assertEqual(len(rows),2)
        self.assertTrue(all(row["canAttack"] and row["gain"]=={"精准":16,"奥术":16} for row in rows))
        s["roster"][0].update(pos=[1,4],facing="左",fixed=True)
        s["laneLoads"]={"下":1}
        rows={row["uid"]:row for row in plan(s)["after"]["casters"]}
        self.assertFalse(rows[1]["canAttack"])
        self.assertEqual(rows[1]["gain"],{})
        self.assertEqual(rows[2]["gain"],{"精准":16,"奥术":16})

    def test_each_gravel_uses_only_its_own_deployments(self):
        s=setup("砾* 砾* 野鬃 远牙 角峰 镜匠")
        rows=plan(s)["after"]["redeploy"]
        self.assertEqual([row["gain"] for row in rows],[{"卡西米尔":4}]*2)
        s["events"]={"deploysByUid":{"1":3,2:7}}
        p=plan(s)
        self.assertTrue(any("再次部署" in flag for flag in p["flags"]))
        rows=p["after"]["redeploy"]
        self.assertEqual({row["uid"]:row["gain"]["卡西米尔"] for row in rows},{1:12,2:24})
        for row in rows:
            ctx=dict(s["events"],waveSeconds=40,sourceUid=row["uid"])
            self.assertEqual(estimate("砾",True,{"卡西米尔":3},ctx,[])["gain"],row["gain"])
        s["roster"][1]["benchOnly"]=True
        self.assertEqual([row["uid"] for row in plan(s)["after"]["redeploy"]],[1])

    def test_six_iberia_if_room_without_exposing_the_back_line(self):
        s=setup("旅骨* 海沫* 温蒂 流明 蓝毒 瑰盐 镜匠* 拉普兰德* 灰喉",bondGoals={"伊比利亚":100})
        s["roster"][1]["sellPrice"]=8
        p=plan(s)
        self.assertEqual(p["after"]["active"]["伊比利亚"],6)
        self.assertFalse(p["after"]["unblocked"])
        limited=plan(dict(s,maxBoard=6))
        self.assertEqual(len(limited["units"]),6)
        self.assertFalse(limited["after"]["unblocked"])
        self.assertFalse(limited["after"]["backlineFirst"])
