"""按 R9 的四本决策重验，未读本轮之后的商店或任何历史目录。"""
import unittest

from stronghold.combat.estimate import plan
from stronghold.market.economy import evaluate
from stronghold.market.market_plan import compact
from stronghold.live.live_plan import infer_active
from stronghold.market.roll_policy import prepare, decide
from stronghold.strategy.miracle import decide_miracle
from tests.test_economy import SAFE
from tests.test_ratings import snapshot
from tests.test_stack_plan import state


def recorded():
    s=snapshot(
        "拉普兰德* 镜匠* 褐果 渡桥 凯瑟琳 空弦 W 华法琳 伺夜 远牙 铃兰 灰喉 旅骨",
        [[3,1],[3,4],None,None,None,[3,2],[2,3],[2,2],[3,3],[1,2],[1,3],None,None],
        protocol="小贾斯汀", mode="个人20", actualDifficulty=19, map="m10", types=["持续","元素"],
        bans="维多利亚 谢拉格 乌萨斯 萨尔贡 炎 灵巧 坚守 奇迹 不屈 奥术".split(),
        custom={}, route="自动", round=9, level=4, life=8, coins=13, upgradeCost=10, brief=True,
        layers={"远见":33,"精准":24,"助力":12,"叙拉古":16},
        store="突袭手雷 斥罪 奥斯塔 褐果 罗比菈塔 流明".split())
    for u in s["roster"]:
        u.update(facing="右",equipment=[])
    return s


def ready(**kw):
    s=state("华法琳 空弦 霍尔海雅 镜匠 拉普兰德 凯瑟琳",round=10,level=4,coins=18,
            upgradeCost=6,route="四合院",layers={"精准":75,"远见":30})
    return dict(s,**kw)


class FiveTiming(unittest.TestCase):
    def test_real_store_keeps_defensive_option(self):
        s=recorded()
        result=compact(plan(s)[0])
        timing=result["fiveTiming"]
        self.assertTrue(timing["preferFour"])
        self.assertIn("霍尔海雅",timing["seek"])
        self.assertEqual((timing["afterUpgrade"],timing["wallet"],timing["buyFive"]),(3,0,0))
        self.assertEqual((result["next"]["op"],result["next"].get("name")),("defend","斥罪"))
        self.assertTrue(result["routes"][1]["defer"])
        self.assertNotIn("defense",timing)
        batch=prepare(s,dict(round=9,rolls=3,weights={"霍尔海雅":100}))
        stop=decide(batch,dict(s,screen="shop"))
        self.assertEqual(stop["op"],"review")
        self.assertIn("斥罪", stop["why"])
        # 已买流明替换 W，即使快判宽裕也要比较剩余 10 金的用途。
        s["roster"].append(dict(uid=14,name="流明",elite=False,facing="右",pos=[2,3]))
        next(u for u in s["roster"] if u["name"]=="W")["pos"]=None
        after=evaluate(dict(s,coins=10,store=[],active=infer_active(s["roster"])),SAFE)
        self.assertTrue(after["fiveTiming"]["preferFour"])
        self.assertNotEqual(after["next"]["op"],"upgrade")

    def test_real_budget_and_available_five(self):
        enough=evaluate(ready(),SAFE)
        self.assertEqual(enough["next"]["op"],"upgrade")
        self.assertFalse(enough["fiveTiming"]["preferFour"])
        # 预留后只余 4 金，需要免费刷新才能买五阶。
        poor=ready(coins=13,upgradeReserve=3)
        self.assertTrue(evaluate(poor,SAFE)["fiveTiming"]["preferFour"])
        self.assertGreater(evaluate(dict(poor,free=1),SAFE)["fiveTiming"]["buyFive"],0)
        # 控制和阻挡缺口高于付费升级的收益，手动预留不能当成补强费花。
        risk=dict(verdict="临界",mass={"高危":.6})
        defense=evaluate(ready(life=8,store=["伊桑"]),risk)
        self.assertEqual(defense["next"]["op"],"defend")
        self.assertIn("控制",defense["next"]["text"])
        self.assertNotEqual(evaluate(ready(life=8,coins=3,upgradeReserve=2,store=["伊桑"]),risk)["next"].get("name"),"伊桑")

    def test_miracle_cannot_override_short_wallet(self):
        s=ready(strategy="奇迹",round=10,coins=13,upgradeCost=10)
        combat=dict(verdict="宽裕",mass={"高危":0},flags=[])
        self.assertNotEqual(decide_miracle(s,combat)["next"]["op"],"upgrade")
        self.assertNotIn("fiveTiming",evaluate(dict(s,level=5),combat))
        self.assertNotIn("fiveTiming",evaluate(dict(s,targets=["Mon3tr"]),combat))
