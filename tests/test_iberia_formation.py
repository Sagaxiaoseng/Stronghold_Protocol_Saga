"""N19 泥沼复盘派生的合成阵容，比较上场收益，未重放真实战斗。"""
import unittest

from stronghold.strategy.end_turn import formation_plan, six_bonus
from tests.test_market_guards import state


def scene(names, **changes):
    s=state(names,map="m06",round=10,level=4,maxBoard=7,actualDifficulty=19,
            laneLoads={"下":1},layers={"伊比利亚":100,"灵巧":40,"精准":100})
    for unit in s["roster"]:
        if unit["name"]=="海沫":
            unit["sellPrice"]=8
    return dict(s,**changes)


def core(s):
    result=dict(s,round=15,bossCenter=[8,3],bossSize=[3,5],laneLoads={})
    result.pop("groups",None)
    return result


class IberiaFormation(unittest.TestCase):
    def test_two_precision_while_stacking_and_three_for_core(self):
        s=scene("旅骨* 海沫* 蓝毒* 空弦* 华法琳* 远牙 阿米娅（医疗） 寒檀",confirmedSurplus=True,
                groups=[dict(id="enemy_1422_lrsldr",count=3,first=2,spacing=4,gate="下",route=0)])
        for u,p in zip(s["roster"],[(4,2,"下"),(5,1,"右"),(6,2,"左"),(5,2,"下"),
                                     (5,3,"下"),(4,3,"下"),None,(4,1,"右")]):
            if p:
                u.update(pos=list(p[:2]),facing=p[2])
        p=formation_plan(s)
        self.assertEqual(p["after"]["active"]["精准"],2)
        self.assertFalse(p["after"]["unblocked"])
        self.assertEqual(p["after"]["warfarin"],[[5,4,14]])
        self.assertEqual(p["after"]["amiya"],[dict(uid=7,target=4,warfarinRanks=[2],gain={"远见":7,"精准":7})])
        self.assertEqual(p["after"]["alchemy"][0]["target"],2)
        final=formation_plan(core(s))["after"]
        self.assertEqual(final["active"]["精准"],3)
        self.assertIn(3,final["precisionTargets"])
        self.assertTrue(final["bluePoison"][0]["agile"])
        self.assertTrue(final["bluePoison"][0]["bossHit"])

    def test_out_of_range_cannot_grant_cast_extra_or_precision_coverage(self):
        s=scene("华法琳* 阿米娅（医疗） 空弦* 旅骨 远牙 蓝毒* 海沫*")
        for unit,point,direction in zip(s["roster"],[[3,3],[2,2],[3,2],[3,1],[5,3],[1,1],[4,1]],
                                        ["下","右","左","右","右","左","右"]):
            unit.update(pos=point,facing=direction,fixed=True)
        p=formation_plan(core(s))["after"]
        self.assertFalse(p["warfarin"])
        self.assertFalse(p["amiya"])
        self.assertIn(6,p["miss"])
        self.assertNotIn(6,p["precisionTargets"])
        self.assertFalse(p["bluePoison"][0]["bossHit"])

    def test_saria_can_copy_active_iberia_without_breaking_front(self):
        s=scene("旅骨* 海沫* 蓝毒* 空弦* 华法琳 镜匠* 引星棘刺 塞雷娅")
        p=formation_plan(s)
        self.assertNotIn("镜匠",[row[1] for row in p["units"]])
        self.assertEqual(p["after"]["copyLayers"],[dict(uid=8,target=7,gain={"伊比利亚":16})])
        self.assertFalse(p["after"]["unblocked"])
        self.assertFalse(p["after"]["backlineFirst"])

    def test_six_iberia_and_transferred_precision(self):
        self.assertGreater(six_bonus("伊比利亚",0),six_bonus("炎",300))
        self.assertGreater(six_bonus("伊比利亚",0),six_bonus("谢拉格",300))
        s=scene("旅骨* 海沫* 蓝毒* 空弦* 华法琳* 霍尔海雅* 引星棘刺 流明 温蒂",maxBoard=8)
        s["layers"]["伊比利亚"]=210
        s["roster"][6]["extraBond"]="精准"
        a=formation_plan(core(s))["after"]
        self.assertEqual(a["active"]["伊比利亚"],6)
        self.assertEqual(a["active"]["精准"],3)
        self.assertEqual(a["bluePoison"],[dict(uid=3,attackBonus=2.1,agile=True,precision=True,bossHit=True)])

    def test_round_14_shelter_requires_three_and_coverage(self):
        s=scene("旅骨* 海沫* 蓝毒* 空弦* 华法琳* 夜莺 流明",round=14,laneLoads={},
                bossCenter=[8,3],bossSize=[3,5])
        self.assertIn(3,formation_plan(s)["after"]["sheltered"])
        s["roster"][-1]["benchOnly"]=True
        self.assertFalse(formation_plan(s)["after"]["sheltered"])
