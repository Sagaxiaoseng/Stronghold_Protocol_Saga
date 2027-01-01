"""m04 道中回归。按局面重建，不依赖实机日志或截图。"""
import unittest

from stronghold.combat.estimate import boxer_pressure, plan
from stronghold.core.board import Board, shop
from stronghold.core.planner import from_state
from stronghold.market.economy import evaluate, market
from stronghold.strategy.end_turn import formation_plan
from stronghold.strategy.finishers import CHEN
from stronghold.strategy.miracle import requested
from stronghold.strategy.position_guard import guard_paths
from tests.test_three_n20_lessons import SAFE, offer, policy, scene


def replay(field,bench="",**values):
    s=scene(field,bench,map="m04",route="炎迅捷",boss="boss_1",types=["频次","致命"],
            custom={CHEN:5,"维什戴尔":6,"莫菲丝":5},
            bans="乌萨斯 莱塔尼亚 伊比利亚 卡西米尔 叙拉古 灵巧 精准 坚守 远见 聚合".split())
    s.update(values)
    return s


def r10(**values):
    s=replay("镜匠*@62 余*@53 W@33 风絮@23 水灯心@22 波登可@12 黍@52 仇白@32",
             "风絮 拜松 陨星 诗怀雅 云迹 水灯心 水月",round=10,life=2,coins=12,upgradeCost=8,
             layers={"炎":54,"迅捷":25,"聚合":24,"灵巧":19,"远见":4},
             store=["莱塔尼亚小鼓","慕斯","凯瑟琳","青枳","斯卡蒂","卡达"])
    return dict(s,**values)


class YanFour(unittest.TestCase):
    def test_two_pairs_share_one_wallet_and_one_reward(self):
        s=r10()
        a=evaluate(s,SAFE)
        v=a["fiveTiming"]["yanFour"]
        self.assertEqual(v["pairs"],["风絮","水灯心"])
        self.assertEqual(set(v["core"]),{CHEN,"塞雷娅"})
        self.assertEqual(set(v["investors"]),{"凛御银灰","可露希尔","老鲤"})
        pool=market(s)
        # 2 血时先预留 3 金。在 9 金内买第三张还要 3 金，最多 6 刷。
        p=shop.at_least_one(sum(pool.counts[:4]),sum(pool.cards[n].remaining for n in v["pairs"]),5)
        self.assertAlmostEqual(v["complete"],1-(1-p)**6,places=5)
        self.assertAlmostEqual(v["viaPair"],v["complete"]*v["ifMerged"],places=5)
        self.assertAlmostEqual(v["viaCore"],v["complete"]*v["coreChance"],places=5)
        self.assertEqual(v["direct"],0)
        self.assertTrue(v["defer"])
        self.assertEqual(a["next"]["op"],"defend")
        self.assertEqual(a["next"]["seek"],v["pairs"])
        self.assertFalse(requested(s))
        self.assertTrue(requested(dict(s,strategy="奇迹")))

    def test_cheap_upgrade_can_win(self):
        costly=evaluate(r10(life=18,upgradeCost=7),SAFE)
        cheap=evaluate(r10(life=18,upgradeCost=1),SAFE)
        self.assertEqual(costly["next"]["op"],"roll")
        self.assertTrue(costly["fiveTiming"]["yanFour"]["defer"])
        self.assertFalse(cheap["fiveTiming"]["preferFour"])
        self.assertEqual(cheap["next"]["op"],"upgrade")

    def test_third_in_shop_and_real_reward(self):
        s=r10(life=18,store=["风絮"])
        a=evaluate(s,SAFE)
        v=a["fiveTiming"]["yanFour"]
        self.assertEqual(v["complete"],1)
        self.assertEqual(v["visible"],["风絮"])
        self.assertEqual((a["next"]["op"],a["next"]["name"]),("buy","风絮"))
        for name in ("风絮","水灯心"):
            result=offer(s,policy(s),name)
            self.assertEqual((result["op"],result.get("name")),("buy",name))
        a=evaluate(r10(eliteChoices=["塞雷娅","凛御银灰","可露希尔"]),SAFE)
        self.assertEqual(a["next"]["name"],"塞雷娅")

    def test_only_real_pairs_and_eligible_five_costs(self):
        s=r10(custom={CHEN:6})
        self.assertNotIn(CHEN,evaluate(s,SAFE)["fiveTiming"]["yanFour"]["targets"])
        for u in s["roster"]:
            if not u.get("pos") and u["name"] in ("水灯心","风絮"):
                u["elite"]=True
        self.assertNotIn("yanFour",evaluate(s,SAFE)["fiveTiming"])
        self.assertNotIn("yanFour",evaluate(r10(route="关闭"),SAFE)["fiveTiming"])

    def test_ground_guard_and_copy_together(self):
        s=replay("余*@53 风絮*@23 水灯心@22 波登可@12 黍@52 仇白@32 维什戴尔@33 塞雷娅@13",
                 level=5,round=11,coins=0,life=2,hires=4,
                 layers={"炎":86,"迅捷":38,"灵巧":20,"聚合":41,"远见":10,"奥术":10,"坚守":11,"维多利亚":4})
        s["roster"][5]["equipment"]=["瓶装烈性反应"]
        r=formation_plan(s)
        self.assertEqual(r["before"]["sariaDefense"][0]["block"],0)
        after=r["after"]
        guard=after["sariaDefense"][0]
        self.assertEqual(guard["block"],3)
        self.assertTrue(guard["lanes"])
        self.assertFalse(guard["windBeforeGuard"])
        self.assertEqual(guard["wind"],2)
        self.assertIn(dict(uid=8,target=2,gain={"炎":16,"聚合":16}),after["copyLayers"])
        self.assertFalse(after["unblocked"])
        self.assertFalse(after["backlineFirst"])
        board=Board("m04")
        self.assertNotIn((1,3),guard_paths(board,{"下":1}))
        self.assertEqual(guard_paths(board,{"上":0,"下":0}),{})

    def test_boxer_at_round_six(self):
        s=replay("镜匠*@62 拜松@63 摆渡人@21 陨星@32 安哲拉@33 哈洛德@23 水灯心@22 波登可@53",
                 "伊桑",round=6,life=23,level=3,coins=9,upgradeCost=9,kind="特异",
                 layers={"炎":2,"坚守":9,"迅捷":3,"灵巧":3})
        s["roster"][2]["facing"]="上"
        profile=from_state(s)
        key="enemy_1118_lidbox_2"
        wave=next(actions for *_,actions in profile.candidates(6) if any(row[0]==key for row in actions))
        s["groups"]=[dict(id=k,count=n,raw=[x,y],first=a,spacing=b,route=m) for k,n,a,b,m,y,x,_ in wave]
        enemy=profile.stats(key,6,"06")
        pressure=boxer_pressure(enemy,525.8)
        self.assertAlmostEqual(pressure["earliest"],6)
        self.assertAlmostEqual(pressure["before"],60.2)
        self.assertAlmostEqual(pressure["after"],773.84)
        self.assertIsNone(boxer_pressure(dict(enemy,talent={}),525.8))
        self.assertIn("拳师解放穿甲风险",plan(s,combat_only=True)[0]["flags"])
