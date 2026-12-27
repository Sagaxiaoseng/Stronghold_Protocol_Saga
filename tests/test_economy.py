"""单人 15 复盘的离线回归。无需客户端或截图。"""
from stronghold.paths import CALIBRATION, PROFILES
import csv
import json
import unittest

from stronghold.core.board import Board, coverage, planner, reach, shop
from stronghold.demo import decide
from stronghold.live.live_plan import integrate
from stronghold.strategy.miracle import market
from stronghold.combat import bounty
from stronghold.market import economy as ec


R11 = json.loads((PROFILES/"单人15_第11回合.json").read_bytes())
SAFE = {"verdict":"宽裕","mass":{}}


def game(names="", **kwargs):
    base = {k:R11[k] for k in ("mode","map","protocol","bans","custom","types")}
    base.update(round=9,life=13,level=5,coins=11,layers={},active={},store=[],
                roster=[dict(name=n.rstrip("*"),elite=n.endswith("*"),uid=i)
                        for i,n in enumerate(names.split(),1)])
    return {**base,**kwargs}


TEAM = "夏栎 承曦格雷伊 水灯心 罗比菈塔* 华法琳 截云* 折光 车尔尼"


class Bounty(unittest.TestCase):
    def test_full_catalog(self):
        keys = {k for k,v in bounty.ACTIONS.items() if v[-1]=="add_enemy_kill_gain_coin" and v[2]>0}
        self.assertEqual(set(bounty.RULES),keys)
        self.assertEqual(len(keys),114)
        self.assertEqual(len({bounty.ACTIONS[k][0] for k in keys}),109)
        with (CALIBRATION/"悬赏难度_对战校准.csv").open(encoding="utf-8-sig") as f:
            data = list(csv.DictReader(f))
        self.assertEqual({x["编号"] for x in data},keys)
        for mode in ("个人20","联机终极"):
            p = planner.Planner(mode)
            for row in data:
                for r in (3,6,9,12):
                    a = bounty.score(p,row["编号"],r)
                    self.assertTrue(0 <= a["risk"] <= 100)
                    if mode=="个人20":
                        self.assertEqual(int(row[f"R{r}风险分"]),a["risk"])

    def test_choices_not_title(self):
        p = planner.Planner("个人20")
        b = bounty.rank(p,["冒失的小弟","新手祭司学徒","投石车"],3)
        bad = b["choices"][-1]
        self.assertEqual((bad["advice"],bad["goldCap"]),("避选",6))
        self.assertEqual([a["hp"] for a in bad["waves"]],[23040,27648])
        self.assertTrue(bounty.rank(p,["山海众头目"],3)["unknown"])
        self.assertEqual(bounty.score(p,"妖怪",3,capabilities={"air":False})["advice"],"避选")
        self.assertEqual(bounty.score(p,"冒失的小弟",3,life=2)["advice"],"避选")
        self.assertEqual(len(bounty.score(p,"enemyInitial_1",13)["waves"]),2)


class Economy(unittest.TestCase):
    def test_same_as_existing_single(self):
        for m in (None,0,100,328):
            p = shop.Shop("个人20",5,miracle=m)
            for n in ("承曦格雷伊","真理","黍","夕"):
                for free in (0,1,3):
                    for b in (0,1,3,4,12):
                        self.assertAlmostEqual(ec.roll_buy(p,5,[n,n],b,free),p.quote(n,b,free)["budgetBuy"])

    def test_multi_price(self):
        for m in (None,125,328):
            p = shop.Shop("个人20",5,miracle=m)
            names = ["承曦格雷伊","黍"]
            # 5 金时第一刷两者均可买，第二刷仅买得起电狗。返刷在各自钱包内结算。
            def miss(ns):
                q = 1-ec.pool_hit(p,5,ns)
                return q*(1-p.rebate)/(1-q*p.rebate)
            self.assertAlmostEqual(ec.roll_buy(p,5,names,5),1-miss(names)*miss(names[:1]))
            self.assertEqual(ec.roll_buy(p,5,["黍"],4),0)
            self.assertGreater(ec.roll_buy(p,5,["黍"],4,vision=80),0)

    def test_upgrade_chains(self):
        s = game(level=2,upgradeCost=2,coins=21,targets=["华法琳"])
        a = ec.evaluate(s,SAFE)
        self.assertEqual([x["upgrade"] for x in a["routes"]],[0,2,13])
        self.assertEqual(a["next"]["planLevel"],4)
        self.assertEqual(len(ec.evaluate(dict(s,upgradeCost=None),SAFE)["routes"]),1)
        self.assertNotEqual(ec.evaluate(dict(s,coins=15),SAFE)["next"]["op"],"upgrade")

    def test_r1_and_r6(self):
        s = game(round=1,level=1,life=23,coins=10,upgradeCost=5,store=["坚守盾牌","折桠","夏栎","慕斯"])
        self.assertEqual(decide(s)["economy"]["next"]["level"],2)
        self.assertEqual(ec.evaluate(dict(s,level=2,coins=5,openingRolled=False),SAFE)["next"]["op"],"roll")
        self.assertAlmostEqual(ec.pool_hit(market(s),2,["折光","截云","云迹",ec.DOG,"蛇屠箱"]),.60659228)
        sixth = game("夏栎 野鬃 折光 截云* 罗比菈塔 云迹",round=6,level=2,coins=9,upgradeCost=3)
        self.assertEqual(ec.evaluate(sixth,SAFE)["next"]["op"],"upgrade")

    def test_r8_r9(self):
        s = game("夏栎 承曦格雷伊 罗比菈塔* 华法琳 截云* 折光 野鬃 云迹",
                 round=8,level=4,upgradeCost=11,store=["华法琳","水灯心","车尔尼"])
        self.assertEqual(ec.evaluate(s,SAFE)["next"]["name"],"华法琳")
        self.assertEqual(ec.evaluate(dict(s,store=["星源"]),SAFE)["next"]["name"],"星源")
        s = game(TEAM+" 野鬃 仇白 云迹",coins=0,store=[ec.DOG],
                 sellPlan=dict(buy=ec.DOG,sell=["野鬃","云迹","仇白"]))
        a = ec.evaluate(s,SAFE)
        self.assertEqual(a["next"]["op"],"freeze")
        sale = a["offers"][0]["sale"]
        self.assertEqual((sale["balance"],sale["liquidDelta"],sale["reject"]),(0,-2,True))
        self.assertAlmostEqual(ec.finish_odds(market(game(TEAM+" "+ec.DOG)),ec.DOG,1,16),.592783425)
        self.assertAlmostEqual(ec.finish_odds(market(game(TEAM+" 野鬃 仇白 云迹 "+ec.DOG)),ec.DOG,1,13,natural=0),.474700761)
        self.assertAlmostEqual(ec.finish_odds(market(s),ec.DOG,2,16),.166290091)

    def test_r10_and_r13(self):
        s = game(TEAM+" 承曦格雷伊",coins=15,round=10,store=[ec.TOY,"星源","凯瑟琳","黍"])
        a = ec.evaluate(s,SAFE)
        self.assertEqual(a["next"]["op"],"roll")
        self.assertTrue(a["offers"][0]["defer"])
        self.assertFalse(any(x["priority"] for x in a["offers"][1:3]))
        self.assertNotEqual(ec.evaluate(dict(s,round=15),SAFE)["next"].get("name"),ec.TOY)
        p = market(game(TEAM+" 承曦格雷伊 黍 老鲤"))
        self.assertAlmostEqual(ec.roll_buy(p,5,["风絮","华法琳",ec.DOG,"赤刃明霄陈","塞雷娅"],5),.44088178)
        x=game("华法琳 华法琳 罗比菈塔* 承曦格雷伊* 截云* 车尔尼 霍尔海雅 风絮 夕 赤刃明霄陈 老鲤 黍 星源 新约能天使",
               round=13,level=6,coins=2,store=["叙拉古正装"])
        self.assertEqual(ec.evaluate(x,SAFE)["next"]["op"],"scout")
        q = market(x).quote("华法琳",2)
        self.assertAlmostEqual(q["budgetHit"],.12979749)
        self.assertEqual(q["budgetBuy"],0)

    def test_r11_free_choice_and_budget(self):
        a = decide(R11)["economy"]
        self.assertEqual(a["next"]["target"],ec.DOG)
        self.assertEqual(a["next"]["tier"],6)
        self.assertEqual(a["next"]["name"],ec.MIMIC)
        five,six = ec.routes(R11,market(R11),["夕"])
        self.assertAlmostEqual(five["complete"],.440118907)
        self.assertEqual(five["sixAccess"],five["complete"])
        self.assertAlmostEqual(six["sixSeen"],.33611506)
        self.assertEqual((six["buy"],six["sixAccess"]),(0,0))
        self.assertEqual(ec.evaluate(dict(R11,gearChoices=[],store=[]),SAFE)["next"]["op"],"roll")
        no_pair = game("承曦格雷伊*",gearChoices=[ec.MIMIC,ec.ARM])
        self.assertNotEqual(ec.evaluate(no_pair,SAFE)["next"]["op"],"gear")

    def test_specific_targets(self):
        s = game("截云",round=10,level=5,coins=5,targets=["赤刃明霄陈"],store=["黍",ec.TOY])
        self.assertEqual(ec.evaluate(s,SAFE)["next"]["op"],"roll")
        s = dict(R11,targets=["夕"],gearChoices=[],store=[])
        self.assertEqual(ec.evaluate(s,SAFE)["next"]["op"],"roll")

    def test_contact(self):
        u=dict(name="夕",uid=1,pos=[3,3],facing="下")
        self.assertNotIn((4,4),reach(u,(3,3)))
        check=coverage(Board("m11"),[u,dict(name="车尔尼",uid=2,pos=[4,3])],{"上":1,"下":1})
        self.assertEqual(check["unguarded"],["下"])
        self.assertEqual(check["turns"][0]["facing"],"右")
        self.assertEqual(check["stops"]["上"],(4,4))

    def test_live_and_uncertain(self):
        s=game(round=3,level=2,coins=4,bounties=["自制投石机","冒失的小弟"],targets=["截云"])
        obs=dict(round=3,life=19,level=2,coins=4,board=[dict(name="华法琳",pos=[1,2],facing="下")],
                 bench=[],store=[dict(kind="empty",slot=1),dict(kind="operator",name="截云",slot=2)])
        report=integrate(obs,s)
        self.assertEqual(report["state"]["roster"][0]["facing"],"下")
        self.assertEqual(len(report["decision"]["economy"]["offers"]),1)
        self.assertEqual(report["decision"]["bounty"]["choices"][-1]["name"],"自制投石机")
        for k in ("bounty","economy"):
            self.assertNotIn(k,report["nextIfUnchanged"])
        self.assertEqual(ec.evaluate(dict(s,store=[dict(kind="operator",name=None)]),SAFE)["next"]["op"],"check")


if __name__ == "__main__":
    unittest.main()
