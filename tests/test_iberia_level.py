"""按泥沼局还原上五前的余额和场面，概率只算刷新，不预先假定未来店面。"""
import unittest

from stronghold.live.local_turn import score, small
from stronghold.market.economy import evaluate, roll_buy
from stronghold.strategy.miracle import market
from tests.test_economy import SAFE
from tests.test_ratings import snapshot
from tests.test_stack_plan import state


def r10():
    s=snapshot("镜匠 云迹 空弦* 旅骨 海沫 铃兰 华法琳 夜莺* 流明 远牙 华法琳 海沫 塞雷娅 历阵锐枪芬",
               [[5,1],None,[3,2],[4,2],[4,1],None,[2,2],[4,3],[3,3],[3,1],None,None,None,None],
               mode="个人20",actualDifficulty=19,map="m06",protocol="小贾斯汀",types=["频次","元素"],
               custom={},bans="炎 维多利亚 谢拉格 萨尔贡 乌萨斯 迅捷 灵巧 远见 突袭 不屈".split(),
               route="伊比利亚",round=10,coins=16,upgradeCost=9,level=4,life=6,store=[],
               layers={"精准":68,"灵巧":31,"伊比利亚":43,"聚合":35,"远见":14})
    for u in s["roster"]:
        u.update(facing="下" if u["name"] in ("夜莺","旅骨") else "右",equipment=[])
    return s


class IberiaLevel(unittest.TestCase):
    def test_paying_nine_for_five_loses_a_pair_and_stacks(self):
        s=r10()
        for combat,reserve in [(SAFE,0),(dict(verdict="临界",mass={"高危":.58}),3)]:
            with self.subTest(reserve=reserve):
                state_,brief=score(s,combat)
                action=small(state_,brief)
                self.assertEqual((action["op"],action["seek"]),("roll",["海沫","旅骨"]))
                self.assertEqual(brief["latePlan"]["carry"],["蓝毒"])
                self.assertTrue(brief["fiveTiming"]["preferFour"])
                self.assertIn("阿米娅（医疗）",brief["fiveTiming"]["new"])
                window=brief["iberia"]
                self.assertEqual(window["need"],{"旅骨":2,"海沫":1})
                stay,up=window["odds"]
                self.assertEqual((stay["wallet"],up["wallet"]),(16-reserve,7-reserve))
                self.assertGreater(stay["buy"],up["buy"])
                self.assertGreater(stay["merge"],up["merge"])
                for row in (stay,up):
                    for k,names in (("buy",["海沫","旅骨"]),("merge",["海沫"])):
                        chance=roll_buy(market(s),row["level"],names,row["wallet"])
                        self.assertAlmostEqual(row[k],chance,places=4)

    def test_shop_cash_and_reward_only(self):
        s=state("旅骨 海沫 蓝毒 云迹 空弦 夜莺 夜莺",route="伊比利亚",level=4,round=8,
                coins=5,store=["夜莺","远牙","星源"])
        result=evaluate(s,SAFE)
        self.assertTrue(result["offers"][0]["rating"]["lineup"]["rewardOnly"])
        self.assertEqual(result["offers"][0]["priority"],0)
        self.assertLess(result["offers"][2]["priority"],97)
        self.assertEqual(result["next"]["op"],"roll")
        for name in ("旅骨","海沫"):
            got=evaluate(dict(s,store=s["store"]+[name]),SAFE)["next"]
            self.assertEqual((got["op"],got["name"]),("buy",name))
        poor=dict(s,store=[],level=3,coins=4,upgradeReserve=1)
        paid=evaluate(poor,SAFE)["iberia"]["odds"][0]
        self.assertEqual((paid["wallet"],paid["buy"],paid["seek"]),(3,0,[]))
        free=evaluate(dict(poor,free=1),SAFE)
        self.assertGreater(free["iberia"]["odds"][0]["buy"],0)
        self.assertEqual((free["next"]["op"],free["next"]["cost"]),("roll",0))

    def test_sixth_member_can_justify_a_paid_upgrade(self):
        s=state("旅骨* 海沫* 蓝毒 深靛 瑰盐",round=9,route="伊比利亚",level=3,
                coins=15,upgradeCost=3)
        for case,targets in ((s,{"温蒂","流明"}),(dict(s,level=4,banned=["温蒂","流明"]),{"艾丽妮","棘刺"})):
            result=evaluate(case,SAFE)
            self.assertEqual(result["iberia"]["need"],{})
            stay,up=result["iberia"]["odds"][:2]
            self.assertEqual(stay["sixth"],0)
            self.assertGreater(up["sixth"],0)
            self.assertEqual(result["next"]["op"],"upgrade")
            self.assertEqual(set(result["next"]["seek"]),targets)
        self.assertNotIn("iberia",evaluate(dict(s,maxBoard=5),SAFE))
        self.assertNotIn("iberia",evaluate(dict(s,banned=["温蒂","流明","棘刺","艾丽妮","引星棘刺"]),SAFE))

    def test_stays_on_three_only_when_there_is_a_target(self):
        s=state("旅骨 海沫 蓝毒 空弦",round=8,route="伊比利亚",level=3,coins=15,upgradeCost=6)
        a=evaluate(s,SAFE)
        self.assertEqual(a["next"]["op"],"roll")
        self.assertEqual(a["next"]["seek"],["旅骨","海沫"])
        self.assertLess(a["iberia"]["odds"][1]["delta"],0)
        self.assertNotIn("iberia",evaluate(s,dict(verdict="高危",mass={})))
        for params in (dict(round=14),dict(target="温蒂"),dict(route="关闭"),dict(strategy="奇迹"),
                       dict(bondGoals={"远见":80}),dict(banned=["旅骨","海沫"])):
            self.assertNotIn("iberia",evaluate(dict(s,**params),SAFE))
