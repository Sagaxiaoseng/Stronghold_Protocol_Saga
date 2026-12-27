"""N19 离线商店回归，复用二次确认和买牌后的实际重算入口。"""
from copy import deepcopy
import unittest

from stronghold.market.roll_policy import prepare, decide, confirmed, replan_purchase, freeze_target
from stronghold.strategy.ratings import Ratings
from tests.test_stack_plan import state


BANS = "维多利亚 谢拉格 乌萨斯 萨尔贡 炎 灵巧 坚守 奇迹 不屈 奥术".split()
SHOP = "萨尔贡浓茶 锡人 承曦格雷伊 安哲拉 陨星".split()
SAFE = dict(verdict="宽裕", mass={})


def scene(names="", **kw):
    return dict(state(names, round=3, level=2, life=23, coins=0, upgradeCost=8,
                      actualDifficulty=19, map="m10", types=["持续","元素"], bans=BANS), **kw)


def plan(s, **order):
    return prepare(s, dict(dict(round=s["round"], weights={"镜匠":95}, rolls=2), **order))


def obs(s, store=SHOP):
    used = sum(bool(u.get("pos") or u.get("deploy")) for u in s["roster"])
    return dict(s, screen="shop", store=store, remaining=s.get("maxBoard",8)-used)


class SynergyLock(unittest.TestCase):
    def test_n19_last_shop(self):
        s = scene("拉普兰德 拉普兰德 镜匠 野鬃 褐果")
        for u, pos in zip(s["roster"], ([4,1],[3,1],[4,2],None,None)):
            u["pos"] = pos
        p = plan(s)
        a = obs(s)
        x = confirmed(p, a, deepcopy(a), 2)
        self.assertEqual((x["op"], x["cost"]), ("freeze", 5))
        self.assertCountEqual(x["members"], ["承曦格雷伊","陨星"])
        self.assertIn("灵巧", x["why"])
        self.assertNotEqual(decide(p, dict(a, frozen=True), 2)["op"], "freeze")
        self.assertEqual(confirmed(p, a, obs(s, ["-"]*5), 2)["op"], "review")
        for opts in (dict(autoFreeze=False),dict(dynamicTargets=False),dict(weights={"陨星":0})):
            self.assertNotEqual(decide(plan(s,**opts), a, 2)["op"], "freeze")

    def test_never_invent_an_activation(self):
        s = scene("拉普兰德")
        p = plan(s)
        for n in ("地灵", "陨星", "云迹", "卡达"):
            # 两张地灵冲突独行。同名陨星只计一人，云迹和卡达本局确实禁用。
            store = ["-", n, "-", "-", "地灵" if n=="地灵" else "陨星"]
            self.assertNotEqual(decide(p, obs(s, store), 2)["op"], "freeze")
        banned = dict(s, banned=["陨星"])
        self.assertNotEqual(decide(plan(banned,weights={"陨星":100}), obs(banned), 2)["op"], "freeze")
        for change in (dict(maxBoard=2), dict(round=15)):
            changed = dict(s,**change)
            self.assertNotEqual(decide(plan(changed), obs(changed), 2)["op"], "freeze")
        held = scene("承曦格雷伊 陨星")
        self.assertIsNone(freeze_target(plan(held), obs(held), 2))

    def test_can_purchase_one_then_keep_the_other(self):
        s = scene("拉普兰德", coins=2)
        p = plan(s, weights={"陨星":100})
        first = decide(p, obs(s), 2)
        self.assertEqual((first["op"], first["name"]), ("buy", "陨星"))
        post = dict(obs(s, SHOP[:-1]+["-"]), coins=0)
        _, fresh = replan_purchase(s, p, first, post)
        fresh["lockOnly"] = True
        second = decide(fresh, post, 2)
        self.assertEqual((second["op"],second["name"],second["cost"]), ("freeze","承曦格雷伊",3))
        self.assertIn("陨星", second["members"])

    def test_respect_remaining_rolls_and_wallet(self):
        s = scene("镜匠", coins=6)
        p = plan(s)
        self.assertIsNone(freeze_target(p,obs(s),0))
        self.assertIsNone(freeze_target(p,obs(s),2))
        self.assertEqual(freeze_target(p,obs(s),0,ending=True)["op"],"freeze")

    def test_w_swift_on_field_and_only_once(self):
        s = scene("W 镜匠 拉普兰德", round=6, level=3, coins=7, waveSeconds=55)
        q = Ratings(s,SAFE)
        for n in ("陨星","忍冬","青枳"):
            self.assertGreater(q.next_copy(n)["swiftDelta"],0)
        p = plan(s)
        choice = decide(p,obs(s,["-","陨星","-","-","-"]))
        self.assertEqual(choice["op"],"review")
        self.assertIn("迅捷",choice["why"])
        for roster in ("镜匠 拉普兰德","W 陨星 镜匠"):
            self.assertEqual(Ratings(scene(roster,round=6),SAFE).next_copy("忍冬")["swiftDelta"],0)
        self.assertEqual(Ratings(dict(s,waveSeconds=5),SAFE).next_copy("陨星")["swiftRest"],12)
        elite = scene("W* 镜匠 拉普兰德", round=6, level=3, layers={"迅捷":16})
        e = Ratings(elite,SAFE).next_copy("陨星")
        self.assertEqual(e["swiftRest"],24)
        self.assertGreater(e["swiftDelta"],q.next_copy("陨星")["swiftDelta"])
        self.assertIn("可跨40层", "".join(e["reasons"]))

    def test_assist_requires_a_use(self):
        s = scene("野鬃 拉普兰德 镜匠", round=4, coins=3)
        row = Ratings(s,SAFE).next_copy("安哲拉")
        self.assertIn("助力",row["defer"])
        self.assertLessEqual(row["buyScore"],20)
        self.assertNotIn("defer", Ratings(dict(s,target="安哲拉"),SAFE).next_copy("安哲拉"))
        funded = scene("野鬃 陨星 承曦格雷伊", round=4, coins=3)
        self.assertNotIn("defer", Ratings(funded,SAFE).next_copy("安哲拉"))

    def test_urgent_four_star_defense_stops_roll(self):
        s = scene("镜匠 拉普兰德", round=8, level=4, coins=6, upgradeCost=10)
        shop = obs(s, ["-","斥罪","-","-","-","-"])
        d = decide(plan(s, risk="高危", weights={"华法琳":95}),shop,1)
        self.assertEqual((d["op"],d["name"]),("review","斥罪"))
        self.assertIn("阻挡",d["why"])
        denied = plan(s, risk="高危", weights={"斥罪":0})
        self.assertEqual(decide(denied,shop,1)["op"],"roll")


if __name__ == "__main__":
    unittest.main()
