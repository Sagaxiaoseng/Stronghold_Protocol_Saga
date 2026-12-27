"""N19 第八回合精准买牌回归。内嵌原局面和原权重，离线测试无需实机目录。"""
import unittest

from stronghold.market.roll_policy import decide, prepare, replan_purchase


def original_order():
    return dict(round=8, rolls=6, floor=3, reserve=0, maxBuys=4, weights={
        "空弦":99, "华法琳":100, "伺夜":99, "忍冬":65, "霍尔海雅":100, "镜匠":99,
        "远牙":94, "斥罪":61, "渡桥":63, "安洁莉娜":56, "野鬃":0, "青枳":0, "夏栎":0,
        "伊桑":68, "卡达":0, "折光":44, "深靛":0, "旅骨":98, "寒檀":75, "星源":54,
        "灰喉":10, "雪猎":53, "承曦格雷伊":63, "W":45, "陨星":41, "地灵":0, "山":0,
    })


def recorded():
    names = "拉普兰德 镜匠 野鬃 褐果 安哲拉 灰喉 深靛 渡桥 镜匠 凯瑟琳 空弦 W".split()
    positions = [[3,1], [4,2], None, [1,2], None, [3,3], None, [2,2], [3,4], None, [3,2], [2,3]]
    roster = [dict(name=n, uid=f"u{i}", pos=p, facing="下" if i==2 else "右",
                   elite=i==1, equipment=[]) for i, (n, p) in enumerate(zip(names, positions), 1)]
    return dict(mode="个人20", actualDifficulty=19, protocol="小贾斯汀", map="m10",
                types=["持续","元素"], custom={}, route="自动", round=8, level=4,
                life=8, coins=15, upgradeCost=11, roster=roster,
                bans="维多利亚 谢拉格 乌萨斯 萨尔贡 炎 灵巧 坚守 奇迹 不屈 奥术".split(),
                layers={"远见":22, "精准":9, "叙拉古":12, "助力":12},
                store="蜂鸣器 华法琳 W 山 陨星 地灵".split())


def shop(s, *units):
    store = ["-", *units] + ["-"]*(5-len(units)) if units else s["store"]
    return dict(s, screen="shop", remaining=0, store=store)


class PrecisionPriorities(unittest.TestCase):
    def test_carry_precedes_bond_substitutes(self):
        s = recorded()
        plan = prepare(s, original_order())
        cards = plan["table"]
        for other in ("伺夜", "旅骨"):
            for key in ("model", "score"):
                with self.subTest(other=other, field=key):
                    self.assertGreaterEqual(cards["霍尔海雅"][key] - cards[other][key], 10)
        action = decide(plan, shop(s, "旅骨", "伺夜", "霍尔海雅"))
        self.assertEqual((action["op"], action.get("name")), ("buy", "霍尔海雅"))

    def test_low_value_precision_alone_does_not_consume_budget(self):
        s = recorded()
        plan = prepare(s, original_order())
        self.assertEqual(decide(plan, shop(s, "旅骨"))["op"], "roll")
        for n in ("远牙","霍尔海雅","旅骨","伺夜"):
            card=plan["table"][n]
            self.assertEqual(card["score"],round(.65*card["dynamic"]+.35*card["model"],1))
        self.assertEqual(plan["table"]["旅骨"]["requested"],98)
        self.assertEqual(plan["table"]["旅骨"]["model"],42)

    def test_bench_completes_potential_not_active_precision(self):
        s = recorded()
        plan = prepare(s, original_order())
        warfarin = decide(plan, shop(s))
        self.assertEqual((warfarin["op"], warfarin.get("name")), ("buy", "华法琳"))
        post = dict(shop(s), coins=12, store=["蜂鸣器", "-", "W", "山", "陨星", "地灵"])
        s, plan = replan_purchase(s, plan, warfarin, post)
        # 复现已核验的远牙买入，不强制新版此时也选远牙。
        s["coins"] = plan["coins"] = 11
        post = dict(shop(s), coins=8, store=["精准狙击镜", "-", "砾", "奥斯塔", "车尔尼", "复奏"])
        s, updated = replan_purchase(s, plan, plan["table"]["远牙"], post)
        self.assertEqual(s["active"]["精准"], 2)
        self.assertIsNone(s["roster"][-1]["pos"])
        self.assertEqual(updated["pending"]["精准"],["远牙"])
        self.assertLess(updated["table"]["旅骨"]["score"], plan["table"]["旅骨"]["score"])
        self.assertEqual(decide(updated, shop(s, "旅骨"), rolls=1)["op"], "roll")
        self.assertEqual(decide(updated, shop(s, "霍尔海雅"), rolls=1)["op"], "buy")

    def test_unusable_and_same_name_reserves_do_not_fill_gap(self):
        s = recorded()
        for name,options in [("远牙",dict(benchOnly=True)),("旅骨",dict(unavailable=True)),
                             ("灰喉",dict(elite=True))]:
            s["roster"].append(dict(name=name,uid=name,**options))
        order=original_order()
        self.assertNotIn("精准",prepare(s,order)["pending"])
        s["roster"].append(dict(name="伺夜",uid="sir"))
        for u in s["roster"]:
            if u.get("pos"):
                u["fixed"]=True
        self.assertNotIn("精准",prepare(s,order)["pending"])
        next(u for u in s["roster"] if u["name"]=="镜匠")["fixed"]=False
        self.assertEqual(len(prepare(s,order)["pending"]["精准"]),1)

    def test_after_mirror_merges_reroll_but_keep_other_bond_value(self):
        s=recorded()
        s["coins"]=4
        s["roster"].pop(1)
        next(u for u in s["roster"] if u["name"]=="镜匠")["elite"]=True
        for name in ("华法琳","远牙","铃兰"):
            s["roster"].append(dict(name=name,uid=name,elite=False,pos=None,equipment=[]))
        order=original_order()
        plan=prepare(s,order)
        obs=shop(s,"归溟幽灵鲨","星源","-","旅骨","远牙")
        obs["store"][0]="坚守盾牌"
        self.assertEqual(decide(plan,obs,3)["op"],"roll")
        sir=decide(plan,shop(s,"伺夜"))
        self.assertEqual((sir["op"],sir.get("name")),("review","伺夜"))
        self.assertIn("叙拉古",sir["why"])
        order["weights"]["旅骨"]=10
        self.assertEqual(prepare(s,order)["table"]["旅骨"]["model"],10)

    def test_zero_weight_still_disables_priority_target(self):
        s, order = recorded(), original_order()
        order["weights"]["霍尔海雅"] = 0
        plan = prepare(s, order)
        self.assertEqual(plan["table"]["霍尔海雅"]["score"], 0)
        self.assertNotEqual(decide(plan, shop(s, "霍尔海雅"))["op"], "buy")

    def test_third_copy_is_a_merge_not_just_a_bond_substitute(self):
        s = recorded()
        for i in (13, 14):
            s["roster"].append(dict(uid=f"u{i}", name="旅骨", elite=False, pos=None,
                                    facing="右", equipment=[]))
        plan = prepare(s, original_order())
        action = decide(plan, shop(s, "旅骨"))
        self.assertTrue(plan["table"]["旅骨"]["merge"])
        self.assertEqual((action["op"], action.get("name")), ("buy", "旅骨"))
