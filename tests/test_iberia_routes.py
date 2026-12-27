"""单阵营路线只关心确定持牌、BP 和空缺，不把候选预写成激活人数。"""
from copy import deepcopy
import unittest

from stronghold.strategy.ratings import activated, counts
from stronghold.strategy.team_routes import select, with_plan


def state(names="", **kwargs):
    roster=[]
    positions=[[2,1],[2,4],[2,3],[3,3],[4,3],[3,4],[4,4],[1,1]]
    for i,n in enumerate(names.split()):
        roster.append(dict(uid=i, name=n.rstrip("*"), elite=n.endswith("*"),
                           pos=positions[i], facing="右", equipment=[]))
    s=dict(mode="个人20", map="m10", protocol="小贾斯汀", level=4, round=8,
           coins=15, life=8, roster=roster, layers={}, store=[], custom={},
           active=activated(counts(roster)), banned=[], bans=[], route="自动")
    s.update(kwargs)
    return s


class SingleFactionRoutes(unittest.TestCase):
    def test_explicit_iberia_has_no_precision_or_agility_requirement(self):
        s=state(route="伊比利亚", bans=["灵巧","精准"])
        original=deepcopy(s)
        result=with_plan(s)
        self.assertEqual(s, original)
        self.assertEqual(result["bondGoals"], {"伊比利亚":None})
        pick,=result["_routes"]["picks"]
        self.assertEqual(pick["name"], "伊比利亚")
        self.assertEqual((pick["nextAt"],pick["maxStage"]), (3,6))
        self.assertIn("旅骨", pick["seek"])
        self.assertIn("海沫", pick["seek"])
        self.assertLessEqual(len(pick["seek"]), 3)

    def test_auto_needs_real_commitment(self):
        for names in ("","深靛","旅骨","砾","砾 砾*"):
            plan=select(state(names))
            self.assertFalse({"伊比利亚","卡西米尔"} & {p["name"] for p in plan["picks"]})
        for names in ("旅骨 海沫","旅骨 温蒂","温蒂 流明"):
            self.assertEqual(select(state(names))["picks"][0]["name"], "伊比利亚")
            self.assertEqual(with_plan(state(names))["bondGoals"], {"伊比利亚":None})
        for names in ("砾 远牙","砾 瑕光","砾 历阵锐枪芬","砾 砾* 野鬃"):
            self.assertEqual(select(state(names))["picks"][0]["name"], "卡西米尔")
        self.assertEqual(select(state("锏 野鬃 薇薇安娜 砾"))["picks"][0]["name"], "四家锏")

    def test_six_needs_distinct_usable_members(self):
        s=state("流明 温蒂 蓝毒 深靛 瑰盐", route="伊比利亚")
        self.assertEqual(select(s)["picks"][0]["nextAt"], 6)
        self.assertIn("旅骨",select(s)["picks"][0]["seek"])
        self.assertEqual(select(state("流明 温蒂 蓝毒 深靛 瑰盐 旅骨",
                                      route="伊比利亚"))["picks"][0]["nextAt"],None)
        pick=select(state("旅骨* 旅骨* 海沫*",route="伊比利亚"))["picks"][0]
        self.assertEqual(pick["nextAt"],3)
        self.assertEqual(pick["held"].count("旅骨"),1)
        s=state("流明 温蒂 深靛",route="伊比利亚")
        s["roster"][-1].update(pos=None,benchOnly=True)
        s["active"]=activated(counts(s["roster"]))
        self.assertEqual(select(s)["picks"][0]["nextAt"],3)
        s["roster"][-1].update(benchOnly=False)
        pick=select(s)["picks"][0]
        self.assertEqual(pick["nextAt"],6)
        self.assertNotIn("深靛",pick["deployed"])
        self.assertNotIn("伊比利亚",s["active"])

    def test_bp_limits_and_manual_goals(self):
        for line in ("伊比利亚","卡西米尔"):
            for changes in (dict(bans=[line]),dict(maxBoard=2)):
                plan=select(state(route=line,**changes))
                self.assertIn(line,plan["blocked"])
                self.assertNotIn(line,[r["name"] for r in plan["picks"]])
            pick=select(state(route=line,maxBoard=5))["picks"][0]
            self.assertEqual(pick["maxStage"],3)
        plan=select(state(route="砾叠层",banned=["砾"]))
        self.assertIn("卡西米尔",plan["blocked"])
        plan=select(state(route="砾叠层"))
        self.assertEqual(plan["picks"][0]["goals"],{"卡西米尔":None})
        self.assertIn("砾",plan["picks"][0]["seek"])
        manual=with_plan(state("旅骨 海沫",route="伊比利亚",bondGoals={"远见":80}))
        self.assertEqual(manual["bondGoals"],{"远见":80})
        self.assertFalse(manual["_routes"]["applied"])
        self.assertIsNone(select(state("旅骨 海沫",route="关闭")))

    def test_transfers_and_unavailable_card_not_recommended(self):
        s=state("温蒂 流明 镜匠",route="伊比利亚",banned=["旅骨"])
        s["roster"][-1]["extraBond"]="伊比利亚"
        s["active"]=activated(counts(s["roster"]))
        pick=select(s)["picks"][0]
        self.assertIn("镜匠",pick["deployed"])
        self.assertEqual(pick["nextAt"],6)
        self.assertNotIn("旅骨",pick["seek"])

