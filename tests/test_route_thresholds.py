"""R8 四本离线复核。旅骨能否补到伊比利亚第三、六人，取决于实际可上场的人。"""
import unittest

from stronghold.market.roll_policy import confirmed, prepare
from tests.test_precision_priorities import original_order, recorded


def member(name, uid, pos=None, **options):
    return dict(uid=uid, name=name, elite=uid in (1,2), pos=pos, facing="右",
                equipment=[], **options)


def scene(iberians, *, full=False, focus=True):
    s = recorded()
    names = ["拉普兰德","镜匠",*iberians]
    names += ["空弦","灰喉","华法琳","W"][:(8 if full else 7)-len(names)]
    positions = [[2,1], [2,4], [2,3], [3,3], [1,2], [4,3], [2,2], [3,4]]
    s.update(route="关闭", layers={}, store=["-", "旅骨", "-", "-", "-", "-"],
             roster=[member(n,i,p) for i,(n,p) in enumerate(zip(names,positions),1)])
    if focus:
        s["bondGoals"]={"伊比利亚":None}
    return s


def offer(s, weight=98):
    order = dict(original_order(), risk="宽裕")
    order["weights"]["旅骨"] = weight
    plan = prepare(s, order)
    obs = dict(s, screen="shop", remaining=8-sum(bool(u.get("pos")) for u in s["roster"]))
    return plan["table"]["旅骨"]["score"], confirmed(plan, obs, dict(obs), 0)


TWO = ("深靛", "蓝毒")
FIVE = (*TWO, "流明", "温蒂", "瑰盐")


class RouteThresholds(unittest.TestCase):
    def test_travel_alchemist_can_complete_both_tiers(self):
        for names in (TWO, FIVE):
            with self.subTest(held=names):
                score, action = offer(scene(names))
                self.assertEqual((action["op"], action.get("name")), ("buy", "旅骨"))
                self.assertGreaterEqual(score, 80)

    def test_full_board_needs_replacement_review_for_six(self):
        score, action = offer(scene(FIVE, full=True))
        self.assertEqual((action["op"], action.get("name")), ("review", "旅骨"))
        self.assertGreaterEqual(score, 60)

    def test_available_reserve_already_completes_tier(self):
        for names, alternative in ((TWO, "流明"), (FIVE, "海沫")):
            with self.subTest(held=names):
                s = scene(names)
                s["roster"].append(member(alternative, 9))
                score, action = offer(s)
                self.assertNotEqual(action["op"], "buy")
                self.assertLess(score, 80)

    def test_unusable_reserve_cannot_create_or_fill_a_gap(self):
        for flag in ("benchOnly", "unavailable"):
            with self.subTest(flag=flag, use="不能作为第二人"):
                s = scene(("流明", "温蒂"))
                # 预留两个空位，避免单纯因为空位不足才被拦住。
                s["roster"][3].update(pos=None, **{flag:True})
                score, action = offer(s)
                self.assertNotEqual(action["op"], "buy")
                self.assertLess(score, 80)
            with self.subTest(flag=flag, use="不能代替第六人"):
                s = scene(FIVE)
                s["roster"].append(member("海沫", 9, **{flag:True}))
                score, action = offer(s)
                self.assertEqual((action["op"], action.get("name")), ("buy", "旅骨"))
                self.assertGreaterEqual(score, 80)

    def test_explicit_zero_blocks_both_tiers(self):
        for names in (TWO, FIVE):
            with self.subTest(held=names):
                score, action = offer(scene(names), weight=0)
                self.assertEqual(score, 0)
                self.assertEqual(action["op"], "roll")

    def test_no_goal_no_premium_for_two_low_tier_members(self):
        score, action = offer(scene(TWO, focus=False))
        self.assertLess(score, 60)
        self.assertEqual(action["op"], "roll")
