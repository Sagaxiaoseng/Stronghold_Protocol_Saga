"""个人 20 离线回归。直接比较所有可抽干员和本店实际行为。"""
from copy import deepcopy
import unittest

from stronghold.market.economy import evaluate
from stronghold.live.local_turn import score, small
from stronghold.strategy.miracle import market
from stronghold.strategy.ratings import Ratings, base
from stronghold.market.roll_policy import prepare, decide
from tests.test_economy import SAFE
from tests.test_ratings import snapshot


def state(names="",**kw):
    options=dict(mode="个人20",actualDifficulty=16,map="m02",protocol="小贾斯汀",bans=[],round=2,
                 level=2,coins=10,upgradeCost=4,route="自动",store=[])
    options.update(kw)
    return snapshot(names,[[2,1],[3,1],[4,1],[1,1],[2,2],[3,2]],**options)


class Opening(unittest.TestCase):
    def test_all_first_copies(self):
        top={"卡达","陨星","拉普兰德","镜匠"}
        for r in (1,2):
            for lv in (1,2):
                for names in ("","灰喉","卡达","云迹","地灵"):
                    if lv==1 and names=="云迹":
                        continue
                    for risk in ("宽裕","临界","高危"):
                        s=state(names,level=lv,round=r)
                        q=Ratings(s,dict(verdict=risk,mass={}))
                        valid={n:q.next_copy(n)["buyScore"] for n,c in market(s).cards.items()
                               if c.remaining and c.tier<=lv and not q.next_copy(n).get("excluded")}
                        expected=(top-set(q.held)).intersection(valid)
                        first=sorted(valid,key=valid.get,reverse=True)[:len(expected)]
                        self.assertEqual(set(first),expected,(r,lv,names,risk,first))
                        self.assertGreater(min(valid[n] for n in expected),
                                           max(v for n,v in valid.items() if n not in expected))

    def test_opener_limits(self):
        self.assertNotIn("拉普兰德",evaluate(state(bans=["叙拉古"]),SAFE)["openingPicks"])
        self.assertNotIn("卡达",evaluate(state(banned=["卡达"]),SAFE)["openingPicks"])
        self.assertNotIn("拉普兰德",evaluate(state("地灵"),SAFE)["openingPicks"])
        self.assertNotIn("卡达",evaluate(state("卡达"),SAFE)["openingPicks"])
        for s in (state(round=3),state(life=3),state("灰喉",maxBoard=1)):
            self.assertFalse(Ratings(s,SAFE).next_copy("陨星").get("openingPick"))
        self.assertEqual(evaluate(state(store=["陨星"],coins=1),SAFE)["next"]["op"],"freeze")
        s=state(store=["陨星","云迹"],targets=["云迹"])
        self.assertEqual(evaluate(s,SAFE)["next"]["name"],"云迹")

    def test_actual_offer(self):
        for n in ("卡达","陨星","拉普兰德","镜匠"):
            s=state(level=1,round=1,store=["角峰",n,"夏栎"])
            self.assertEqual(evaluate(s,SAFE)["next"]["name"],n)
        s=state("卡达",store=["云迹","陨星"])
        a=evaluate(s,SAFE)
        self.assertEqual(a["next"]["name"],"陨星")
        self.assertIn("灵巧",a["offers"][1]["rating"]["unlocks"])
        self.assertGreater(a["offers"][0]["rating"]["agilityDelta"],0)
        self.assertEqual(Ratings(state(),SAFE).next_copy("卡达")["layers"]["gain"],{})
        self.assertFalse(Ratings(state(bans=["灵巧"]),SAFE).next_copy("云迹")["agilityDelta"])

    def test_roll_list(self):
        s=state(round=1,level=1,coins=7)
        obs=dict(s,screen="shop",actualDifficulty=16,store=["随身身份牌","陨星","角峰","灰喉"])
        a=prepare(s,dict(round=1,weights={"角峰":5},rolls=1))
        self.assertEqual(decide(a,obs)["op"],"review")
        for weight,op in [(95,"buy"),(0,"roll")]:
            a=prepare(s,dict(round=1,weights={"陨星":weight,"角峰":5},rolls=1))
            self.assertEqual(decide(a,obs)["op"],op)

    def test_combat_and_potential(self):
        for name,before in [("野鬃",42.9),("慕斯",58.1),("砾",29.3),("伊桑",16.2)]:
            self.assertLess(base(name)["combat"],before)
        for name,power in [("镜匠",100),("拉普兰德",95.1),("卡达",47),("陨星",13.7),("云迹",55.9)]:
            self.assertEqual(base(name)["combat"],power)
        for name,old in [("卡达",40),("陨星",29.7),("云迹",60.8)]:
            self.assertGreater(base(name)["score"],old)


class Stacking(unittest.TestCase):
    def test_archers(self):
        s=state("空弦 灰喉 渡桥",round=6,level=3,store=["空弦"])
        r=Ratings(s,SAFE).next_copy("空弦")
        self.assertEqual(r["pairPlan"]["nextRest"],dict(精准=12,远见=12))
        self.assertEqual(r["layers"]["gain"],dict(精准=6,远见=6))
        self.assertEqual(evaluate(s,SAFE)["next"]["name"],"空弦")
        for a,b,amount in ((False,False,12),(False,True,18),(True,True,24)):
            s=state("空弦 空弦 灰喉 渡桥",round=6,level=3)
            s["roster"][0].update(elite=a,facing="右")
            s["roster"][1].update(elite=b,facing="左")
            before=deepcopy(s)
            actual=evaluate(s,SAFE)
            plan=actual["stackPlan"]["archers"]
            self.assertEqual(plan["changes"],0)
            self.assertEqual(plan["nextRest"],dict(精准=amount,远见=amount))
            self.assertEqual(sum(u["layers"]["gain"]["精准"] for u in actual["held"][:2]),amount)
            self.assertEqual(s,before)

    def test_archers_limits(self):
        self.assertIsNone(Ratings(state("空弦",level=3,round=6),SAFE).next_copy("空弦")["pairPlan"])
        s=state("空弦 灰喉 渡桥",round=15,level=3)
        self.assertIsNone(Ratings(s,SAFE).next_copy("空弦")["pairPlan"])
        q=Ratings(dict(s,round=5,maxBoard=3),SAFE)
        self.assertIsNone(q.next_copy("空弦")["pairPlan"])
        s=state("空弦 空弦 灰喉 渡桥",round=6,level=3)
        p=evaluate(s,SAFE)["stackPlan"]["archers"]
        self.assertEqual([u["facing"] for u in p["units"]],["右","左"])

    def test_warfarin(self):
        for n,size in (("华法琳",1),("华法琳*",2)):
            s=state("华法琳 霍尔海雅 "+n,round=8,level=4,active={"精准":2},waveSeconds=80)
            _,out=score(s,SAFE)
            self.assertEqual(out["protect"][0],"华法琳")
            aims=out["stackPlan"]["aims"]
            self.assertEqual([a["target"] for a in aims],["霍尔海雅"]*size)
            self.assertEqual(sum(a["conditional"]["精准"] for a in aims),7 if size==1 else 21)
            self.assertEqual(small(s,out)["core"],"华法琳")
        s=state("华法琳",round=8,level=4,maxBoard=1)
        self.assertIsNone(Ratings(s,SAFE).next_copy("霍尔海雅")["replace"])
        s["roster"][0].pop("pos")
        self.assertFalse(evaluate(s,SAFE)["stackPlan"]["aims"])


class Levels(unittest.TestCase):
    def test_two_to_three(self):
        s=state("灰喉 灰喉 截云",round=4,coins=14,upgradeCost=3)
        a=evaluate(s,SAFE)
        self.assertEqual(a["next"]["op"],"roll")
        now,up=a["routes"][:2]
        wind=now["stackOdds"]["风絮"]
        self.assertAlmostEqual(wind["viaPair"],now["complete"]*wind["choice"],delta=.00002)
        self.assertEqual(wind["direct"],0)
        self.assertGreater(wind["choice"],0)
        self.assertGreater(up["stackOdds"]["风絮"]["direct"],0)
        for r in (5,6):
            self.assertEqual(evaluate(dict(s,round=r),SAFE)["next"]["op"],"upgrade")
        seen=evaluate(dict(s,round=6,store=["灰喉"]),SAFE)
        self.assertEqual(seen["next"]["name"],"灰喉")
        self.assertEqual(seen["windOption"]["ifMerged"],wind["choice"])
        s.update(round=6,store=[],coins=3)
        self.assertNotEqual(evaluate(s,SAFE)["next"]["op"],"upgrade")

    def test_wind_reward(self):
        s=state("截云",round=4,eliteChoices=["风絮","车尔尼","历阵锐枪芬"])
        a=evaluate(s,SAFE)
        self.assertEqual(a["next"]["name"],"风絮")
        self.assertEqual(a["pivot"],"炎灵巧")
        self.assertEqual(a["windOption"]["need"],1)
        self.assertNotIn("windOption",evaluate(dict(s,bans=["炎"]),SAFE))
        self.assertNotIn("pivot",evaluate(dict(s,eliteChoices=["车尔尼","历阵锐枪芬","空弦"]),SAFE))
        s=state("风絮 截云",round=5,bans=["灵巧"])
        self.assertEqual(evaluate(s,SAFE)["routePlan"]["picks"][0]["goals"],{"炎":None})

    def test_four_to_five(self):
        kw=dict(round=8,level=4,coins=14,upgradeCost=0,route="炎灵巧")
        s=state("风絮 截云",**kw)
        a=evaluate(s,SAFE)
        self.assertFalse(a["foundation"]["ready"])
        self.assertTrue(a["comparison"][1]["defer"])
        self.assertGreater(a["comparison"][1]["beforeLevel"],a["comparison"][0]["net"])
        self.assertEqual(a["next"]["op"],"roll")
        self.assertFalse(evaluate(dict(s,round=12),SAFE)["comparison"][1]["defer"])
        self.assertNotIn("foundation",evaluate(dict(s,targets=["黍"]),SAFE))
        opening=evaluate(state("风絮 截云 拜松",**kw),SAFE)
        self.assertTrue(opening["foundation"]["ready"])
        self.assertNotIn("炎",opening["held"][0]["layers"]["gain"])
        a=evaluate(state("风絮 截云 拜松",hires=2,**kw),SAFE)
        self.assertTrue(a["foundation"]["ready"])
        self.assertFalse(a["comparison"][1]["defer"])
        self.assertEqual(a["next"]["op"],"upgrade")
        a=evaluate(state("云迹 卡达",**dict(kw,route="四合院")),SAFE)
        self.assertTrue(a["foundation"]["preferFour"])
        self.assertNotEqual(a["next"]["op"],"upgrade")
