"""小贾上二、低本过渡牌及付费转职的离线回归。"""
from copy import deepcopy
import unittest

from stronghold.core.board import shop
from stronghold.market.economy import evaluate
from stronghold.combat.estimate import plan
from stronghold.market.market_plan import compact
from stronghold.strategy.miracle_opening import fund_opening
from stronghold.market.offer_value import gear_score
from stronghold.strategy.ratings import Ratings
from stronghold.market.roll_policy import prepare, decide
from tests.test_economy import SAFE
from tests.test_stack_plan import state


RISK=dict(verdict="高危",mass={"高危":1},flags=["折射机制"])


class FundOpening(unittest.TestCase):
    def test_rolls_and_risk(self):
        for roll in range(1,7):
            s=state(round=1,level=1,coins=4+roll,upgradeCost=5,store=["灰喉","角峰","杰克"])
            self.assertEqual(evaluate(s,SAFE)["next"]["op"]=="upgrade",roll==6)
        for protocol in ("小贾斯汀","私募基金","band_fund"):
            s=state("镜匠 卡达 幽灵鲨",round=2,level=1,coins=5,upgradeCost=4,
                    protocol=protocol,store=["灰喉","镜匠","灰喉","盟约之币"])
            action=evaluate(s,SAFE)["next"]
            self.assertEqual((action["op"],action["level"],action["cost"]),("upgrade",2,4))
            self.assertEqual(evaluate(s,RISK)["next"]["name"],"镜匠")
            self.assertIsNone(fund_opening(dict(s,level=2)))
            self.assertIsNone(fund_opening(dict(s,protocol="夕")))
            self.assertIsNone(fund_opening(dict(s,protocol="缪尔赛思")))
        first=state(round=1,level=1,coins=10,upgradeCost=5,store=["镜匠"])
        self.assertEqual(evaluate(first,SAFE)["next"]["name"],"镜匠")
        bought=state("镜匠",round=1,level=1,coins=8,upgradeCost=5)
        self.assertEqual(evaluate(bought,SAFE)["next"]["op"],"upgrade")

    def test_budget_and_missing_price(self):
        s=state("镜匠 卡达",round=2,level=1,coins=5,upgradeCost=4,store=["霜叶"])
        for d in ({},dict(upgradeCost=None),dict(coins=3),dict(upgradeReserve=2)):
            action=evaluate(dict(s,**d),SAFE)["next"]
            self.assertEqual((action["op"],action["name"]),("buy","霜叶"))
        self.assertEqual(evaluate(dict(s,upgradeReserve=4),SAFE)["next"]["op"],"freeze")
        self.assertEqual(evaluate(dict(s,remainingSeconds=0),SAFE)["next"]["op"],"wait")
        self.assertEqual(evaluate(dict(s,remainingSeconds=2),SAFE)["next"]["op"],"hold")
        p=prepare(s,dict(round=2,weights={"霜叶":100},rolls=3))
        result=decide(p,dict(s,screen="shop",actualDifficulty=16,store=["盟约之币","霜叶","灰喉","角峰"]))
        self.assertEqual((result["op"],result["name"]),("buy","霜叶"))

    def test_miracle_and_summary(self):
        s=state("镜匠 卡达 幽灵鲨",round=2,level=1,coins=5,upgradeCost=4,
                strategy="奇迹",store=["灰喉","镜匠","灰喉"],brief=True)
        for strat in ("自动","奇迹","通用"):
            out=plan(dict(s,strategy=strat))[0]
            self.assertEqual(compact(out)["next"]["op"],"upgrade")
            ready=compact(plan(dict(s,commandReady=True,strategy=strat))[0])["next"]
            self.assertEqual(ready["op"],"command")
        initial=state(round=1,level=1,coins=4,upgradeCost=5,commandReady=True,store=["镜匠"])
        self.assertEqual(evaluate(initial,SAFE)["next"]["op"],"command")
        p=prepare(initial,dict(round=1,weights={"镜匠":100},rolls=1))
        self.assertIn("私募基金",decide(p,dict(initial,screen="shop",actualDifficulty=16))["why"])


class Filler(unittest.TestCase):
    def test_r6_search_budget(self):
        # N20 灵巧 79989099，R6 买复奏后的第二刷，旧阵容和原店独立重算。
        s=state("镜匠 卡达 霜叶 哈洛德 拜松 云迹* 霍尔海雅 复奏",round=6,level=3,
                life=16,map="m03",coins=8,hires=1,upgradeCost=10,brief=True,
                custom={"赤刃明霄陈":5,"莫菲丝":5,"维什戴尔":6,"新约能天使":6},
                layers={"灵巧":25,"谢拉格":4,"炎":2,"坚守":2,"奥术":10},
                active={"奥术":2,"灵巧":3,"奇迹":2},
                bans="叙拉古 伊比利亚 维多利亚 乌萨斯 萨尔贡 坚守 助力 不屈 聚合 奥术".split(),
                store="截云 诗怀雅 青枳 铸铁 定期存折".split())
        for u,pos in zip(s["roster"],[[4,1],[5,2],[4,2],[3,2],[4,3],[5,1],[4,4],None]):
            u.update(pos=pos,facing="右",copies=3 if u["elite"] else 1)
        combat=dict(verdict="临界",mass={"临界":1},flags=["隐匿机制"],
                    enemyMix=dict(air=0,armor=0,resist=.185,crowd=.95,boss=False,fast=.006,light=.722,lowRes=.086))
        act=evaluate(s,combat)["next"]
        self.assertEqual((act["op"],act.get("seek")),("roll",["空弦"]))
        self.assertIn("青枳",act["text"])
        seen=evaluate(dict(s,store=["截云","空弦","定期存折"]),combat)["next"]
        self.assertEqual(seen.get("name"),"空弦")

    def test_defensive_roles(self):
        s=state("镜匠 卡达 霜叶 云迹",round=4,store=["拜松","哈洛德"],bondGoals={})
        d=evaluate(s,RISK)
        self.assertNotIn(d["next"].get("name"),s["store"])
        self.assertTrue(all(o["rating"]["buyScore"]<=20 and o["defer"] for o in d["offers"]))
        self.assertNotIn("defer",Ratings(state("卡达",round=4),RISK).next_copy("拜松"))
        self.assertNotIn("defer",Ratings(s,dict(RISK,flags=["前排承压"])).next_copy("哈洛德"))

    def test_precision_requires_core(self):
        for add in (""," 空弦"):
            s=state("镜匠 卡达 云迹* 霍尔海雅"+add,round=6,level=3,coins=9,route="四合院",
                    store=["折光","截云"],bondGoals={"精准":100})
            q=Ratings(s,SAFE)
            for n in s["store"]+["灰喉","雪猎","伺夜"]:
                row=q.next_copy(n)
                self.assertEqual("defer" in row,not add)
                if not add:self.assertLessEqual(row["buyScore"],20)
            self.assertNotIn("defer",q.next_copy("旅骨"))  # 还能给霍尔海雅叠层
            if not add:
                r=evaluate(s,SAFE)
                self.assertTrue(all(n not in r["targets"] for n in s["store"]))
                self.assertNotIn(r["next"].get("name"),s["store"])
                self.assertGreater(q.next_copy("空弦")["buyScore"],q.next_copy("折光")["buyScore"])
        for names in ("仇白 风絮","截云 截云"):
            row=Ratings(state(names,round=6,level=3,bondGoals={"炎":100}),SAFE).next_copy("截云")
            self.assertNotIn("defer",row)


class PaidGear(unittest.TestCase):
    def setUp(self):
        self.s=state("截云 仇白 车尔尼",round=10,level=6,coins=9,store=["炎国短刀"],
                     inventory=["变形同构体"],transferTargets={"车尔尼":"炎"})

    def test_no_paid_fallback(self):
        for r,c in [(4,SAFE),(10,SAFE),(14,RISK),(15,SAFE)]:
            s=dict(self.s,round=r,transferTargets={})
            q=Ratings(s,c)
            for name,g in shop.GEAR.items():
                item=gear_score(name,q,["截云"],g["basePrice"])
                self.assertLessEqual(item["buyScore"],5,name)
                self.assertTrue(item["defer"])
        for item in ["炎国短刀","见钱眼开玩偶","博士投影","人事部文档","定期存折","拟态物质"]:
            s=state("灰喉 灰喉",level=6,round=10,coins=12,transferTargets={},store=[item])
            eco=evaluate(s,SAFE)
            self.assertNotEqual(eco["next"].get("name"),item)
            self.assertFalse(eco["comparison"][0]["gear"])
        s["gearChoices"]=["拟态物质","双模机械臂"]
        self.assertEqual(evaluate(s,SAFE)["next"]["name"],"拟态物质")

    def test_missing_part_and_legality(self):
        s=self.s
        before=deepcopy(s)
        for piece,missing in (("变形同构体","炎国短刀"),("炎国短刀","变形同构体")):
            st=dict(s,inventory=[piece],store=[missing])
            item=gear_score(missing,Ratings(st,SAFE),[])
            self.assertGreaterEqual(item["buyScore"],80)
            self.assertEqual(item["target"],"车尔尼")
            self.assertTrue(item["transfer"]["unlock"])
            self.assertEqual(evaluate(st,SAFE)["next"]["name"],missing)
            alt=deepcopy(st);alt["inventory"]=[];alt["roster"][-1]["equipment"]=[piece]
            self.assertTrue(gear_score(missing,Ratings(alt,SAFE),[])["transfer"]["ready"])
        self.assertEqual(s,before)
        for d in [dict(transferTargets={"仇白":"炎"}),dict(transferTargets={"锏":"炎"}),
                  dict(transferTargets={"车尔尼":"灵巧"}),dict(inventory=["炎国短刀"]),
                  dict(inventory=["变形同构体","炎国短刀"]),dict(bans=["炎"])]:
            self.assertTrue(gear_score("炎国短刀",Ratings(dict(s,**d),SAFE),[])["defer"])
        for change in [dict(extraBond="精准"),dict(equipment=["歌利亚头盔"])]:
            st=deepcopy(s);st["roster"][-1].update(change)
            self.assertTrue(gear_score("炎国短刀",Ratings(st,SAFE),[])["defer"])

    def test_model_cannot_override(self):
        s=self.s
        order=dict(round=10,weights={"炎国短刀":100,"精准狙击镜":100,"拟态物质":100,"见钱眼开玩偶":100},
                   rolls=1,gearLast=True)
        def choose(st,n):
            p=prepare(st,order)
            obs=dict(st,screen="shop",actualDifficulty=16,store=[n]+["-"]*5)
            return decide(p,obs)
        self.assertEqual(choose(s,"炎国短刀")["op"],"buy")
        for n in ("精准狙击镜","拟态物质","见钱眼开玩偶"):
            self.assertEqual(choose(s,n)["op"],"roll")
        for high in (80,70):
            order["high"]=high
            self.assertEqual(choose(dict(s,inventory=[]),"炎国短刀")["op"],"review")
        self.assertEqual(choose(dict(s,transferTargets={}),"炎国短刀")["op"],"roll")


if __name__=="__main__":
    unittest.main()
