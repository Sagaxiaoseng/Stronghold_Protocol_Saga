"""转职球、付费补件与主输出的实际盟约收益。"""
import unittest

from stronghold.market.offer_value import MATERIAL, ORB, gear_score, transfer_purchase
from stronghold.strategy.lineup_value import output_factor, transfer
from stronghold.strategy.operator_traits import member_bonds
from stronghold.strategy.ratings import Ratings
from tests.test_economy import SAFE
from tests.test_focus import team


CHEN="赤刃明霄陈"
YAN=f"仇白 风絮 凛御银灰 角峰 {CHEN}"
ICE=MATERIAL["谢拉格"]
SPEED=dict(mode="联机终极",speedKill=True,players=4)


def rate(names=YAN, **changes):
    opts=dict(round=12,level=5,bondGoals={},inventory=[ICE])
    return Ratings(team(names,**{**opts,**changes}),SAFE)


class FinisherTransfer(unittest.TestCase):
    def test_speed_kill_chen_unlocks_kjerag_with_either_component(self):
        q=rate(**SPEED)
        for option in (transfer(q,q.field),transfer_purchase(ORB,q),transfer_purchase(ICE,rate(inventory=[ORB],**SPEED))):
            self.assertEqual((option["target"],option["bond"]),(CHEN,"谢拉格"))
            self.assertTrue(option["unlock"])
            self.assertGreater(option["finisherBonus"],0)

    def test_without_orb_no_paid_chase_outside_coop_speed_kill(self):
        for mode in ({},{"speedKill":True},{"mode":"联机终极"},dict(SPEED,players=1)):
            s=team(YAN,inventory=[],round=12,level=5,bondGoals={"谢拉格":100},**mode)
            s["roster"][-1]["equipment"]=[ICE]
            q=Ratings(s,SAFE)
            self.assertIsNone(transfer_purchase(ORB,q))
            self.assertTrue(transfer(q,q.field)["optional"])
            option=transfer_purchase(ICE,rate(inventory=[ORB],**mode))
            self.assertEqual(option["target"],CHEN)
            self.assertIn("伤害+25%",option["reason"])
            self.assertGreater(transfer_purchase(ICE,rate(inventory=[ORB],**SPEED))["bonus"],
                               option["bonus"])

    def test_solo_held_orb_allows_zero_layer_kjerag(self):
        for names,unlock in ((YAN,True),(YAN+" 圣聆初雪",False)):
            q=rate(names,inventory=[ORB],layers={})
            paid=gear_score(ICE,q,[],2)
            self.assertEqual(paid["target"],CHEN)
            self.assertEqual(paid["transfer"]["unlock"],unlock)
            self.assertIn("谢拉格0层",paid["reason"])
            self.assertIn("伤害+25%",paid["reason"])
            q=rate(names,inventory=[ORB,ICE],layers={})
            own=transfer(q,q.field,orb_owned=True)
            self.assertEqual(own["target"],CHEN)
            self.assertEqual(own["unlock"],unlock)
            self.assertFalse(own["optional"])
            self.assertIsNone(transfer_purchase(ICE,q))
            self.assertNotIn("target",transfer(q,q.field))

    def test_held_orb_must_be_available_to_chen(self):
        s=team(YAN,round=12,level=5,inventory=[],bondGoals={})
        s["roster"][0]["equipment"]=[ORB]
        self.assertIsNone(transfer_purchase(ICE,Ratings(s,SAFE)))
        s["roster"][-1]["equipment"]=s["roster"][0].pop("equipment")
        self.assertEqual(transfer_purchase(ICE,Ratings(s,SAFE))["target"],CHEN)
        q=Ratings(dict(s,inventory=[ICE]),SAFE)
        self.assertEqual(transfer(q,q.field,orb_owned=True)["target"],CHEN)
        for opts in ({"bans":["谢拉格"]},{"transferTargets":{}},{"inventory":[ICE]}):
            self.assertIsNone(transfer_purchase(ICE,Ratings(dict(s,**opts),SAFE)))
        s["roster"][-1]["equipment"].append("坚守盾牌")
        self.assertIsNone(transfer_purchase(ICE,Ratings(s,SAFE)))

    def test_same_name_or_bench_cannot_fake_third_kjerag(self):
        s=team(YAN.replace("角峰 ",CHEN+" "),round=12,level=5,inventory=[ORB],bondGoals={})
        s["roster"][3]["extraBond"]="谢拉格"
        q=Ratings(s,SAFE)
        self.assertEqual(q.before["谢拉格"],2)
        self.assertIsNone(transfer_purchase(ICE,q))
        q=rate(inventory=[ORB,ICE])
        field=[u for u in q.field if u["name"]!="角峰"]
        self.assertNotEqual(transfer(q,field,orb_owned=True).get("target"),CHEN)

    def test_orb_has_to_use_the_proposed_field(self):
        q=rate(**SPEED)
        field=[u for u in q.field if u["name"]!="角峰"]
        self.assertFalse(transfer(q,field).get("unlock"))
        self.assertTrue(transfer(q,q.field)["unlock"])

    def test_scope_separate_from_transfer_and_checks_center_distance(self):
        def scope(center):
            q=rate(CHEN,bossSize=[3,5],bossCenter=center,inventory=[])
            return gear_score("精准狙击镜",q,[],0)
        self.assertIsNone(scope([4,1])["target"])
        self.assertIsNone(scope([5,1])["target"])
        self.assertEqual(scope([4,2])["target"],CHEN)
        self.assertNotIn("transfer",scope([4,2]))

    def test_no_automatic_arts_or_precision_on_chen(self):
        for bond in ("奥术","精准"):
            s=team(YAN+" 卡达 空弦",round=12,level=5,bondGoals={bond:100},inventory=[])
            s["roster"][4]["equipment"]=[MATERIAL[bond]]
            for targets,expected in ((None,None),({},None),({CHEN:bond},CHEN)):
                q=Ratings(dict(s,transferTargets=targets),SAFE)
                self.assertEqual(transfer(q,q.field).get("target"),expected)
                self.assertEqual((transfer_purchase(ORB,q) or {}).get("target"),expected)

    def test_do_not_force_gear(self):
        for q in (rate(inventory=[],**SPEED),rate(bans=["谢拉格"],**SPEED),rate(transferTargets={},**SPEED),
                  rate(YAN.replace("角峰 ",""),**SPEED),rate(YAN.replace("风絮 ",""),**SPEED)):
            self.assertIsNone(transfer_purchase(ORB,q))
            self.assertIn("defer",gear_score(ORB,q,[]))
        q=rate(bans=["谢拉格"])
        self.assertNotIn("target",transfer(q,q.field))
        for extra in (dict(equipment=["坚守盾牌"]),dict(extraBond="灵巧")):
            s=team(YAN,round=12,level=5,bondGoals={},inventory=[ICE],**SPEED)
            s["roster"][-1].update(extra)
            self.assertIsNone(transfer_purchase(ORB,Ratings(s,SAFE)))

    def test_active_kjerag_has_value_without_cold(self):
        names=YAN+" 圣聆初雪"
        self.assertIn("伤害+25%",transfer_purchase(ORB,rate(names,**SPEED))["reason"])
        q=rate(names,layers={"谢拉格":100},**SPEED)
        option=transfer_purchase(ORB,q)
        self.assertEqual(option["target"],CHEN)
        self.assertFalse(option["unlock"])
        self.assertIn("100层",option["reason"])

    def test_casters_can_share_the_other_family(self):
        names="圣聆初雪 艾雅法拉 凛御银灰 霍尔海雅 空弦 华法琳 车尔尼"
        for name,bond in (("圣聆初雪","莱塔尼亚"),("艾雅法拉","谢拉格")):
            q=rate(names,inventory=[MATERIAL[bond]])
            for option in (transfer(q,q.field),transfer_purchase(ORB,q)):
                self.assertEqual((option["target"],option["bond"]),(name,bond))
                self.assertTrue(option["unlock"])

    def test_only_unconditional_kjerag_damage_is_counted(self):
        for unit,expected in ((dict(name="圣聆初雪"),1.25),(dict(name=CHEN),1.),
                              (dict(name=CHEN,extraBond="谢拉格"),1.25),(dict(name="魔王"),1.25)):
            def factor(count):
                return output_factor(unit["name"],False,{"谢拉格":count},{"谢拉格":200},75,member_bonds(unit))
            self.assertAlmostEqual(factor(2),1.)
            for count in (3,6):
                self.assertAlmostEqual(factor(count),expected)
