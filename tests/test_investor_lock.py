"""复现 m05 第六回合末，八人已上场，山可以用电话找锡人。"""
import unittest
from unittest.mock import Mock, patch

from stronghold.live.pilot import Pilot, last_shop_warning
from stronghold.market.economy import evaluate
from stronghold.market.recruit_gear import PHONE
from stronghold.market.roll_policy import prepare, confirmed, freeze_target
from tests.test_ratings import snapshot
from tests.test_yan_trade import SAFE, scene


def r6(**changes):
    s = snapshot("陨星 风絮* 镜匠* 山 仇白 陨星 诗怀雅 波登可 卡达",
                 [[3,1],[3,3],[5,3],[5,2],[3,2],[5,4],[3,4],[4,3]],
                 map="m05", actualDifficulty=20, protocol="小贾斯汀", route="炎灵巧",
                 custom={"赤刃明霄陈":5,"莫菲丝":5}, types=["元素","频次"], boss="boss_2",
                 bans="阿戈尔 谢拉格 伊比利亚 莱塔尼亚 乌萨斯 灵巧 助力 远见 突袭 聚合".split(),
                 round=6, level=3, coins=0, upgradeCost=9, life=17, hires=2,
                 layers={"灵巧":33,"炎":6}, screen="shop", remaining=0,
                 store="- 云迹 风丸 锡人 水灯心".split())
    return dict(s, **changes)


def plan(s, **opts):
    return prepare(s, dict(dict(round=s["round"], weights={"仇白":95}, rolls=2), **opts))


class InvestorLock(unittest.TestCase):
    def test_last_slot_and_shop_unchanged(self):
        s = r6()
        p = plan(s)
        hit = confirmed(p,s,s,1)
        self.assertEqual((hit["op"],hit["slot"],hit["name"]), ("freeze",4,"锡人"))
        self.assertIn("仍差一名",hit["why"])
        self.assertIn("五本",hit["why"])
        self.assertIsNone(freeze_target(p,dict(s,frozen=True),2))
        self.assertEqual(confirmed(p,s,dict(s,store=["-"]*5),1)["op"],"review")
        a = evaluate(dict(s,store=[{"kind":"empty"},*s["store"][1:]]),SAFE)
        self.assertEqual(a["next"]["op"],"freeze")

    def test_owned_phone_has_a_real_alternative(self):
        s = r6(inventory=[PHONE])
        a = confirmed(plan(s),s,s,1)
        self.assertEqual(a["op"],"review")
        self.assertIn("简易通讯机给山",a["why"])
        self.assertIn("冻结",a["why"])
        self.assertEqual(evaluate(dict(s,endTurn=True),SAFE)["next"]["op"],"check")

    @patch("stronghold.live.pilot.emit")
    def test_manual_zero_gold_is_advisory_even_on_full_board(self,emit):
        obs = r6()
        obs.pop("roster")
        pilot = object.__new__(Pilot)
        pilot.shop = Mock()
        pilot.shop.scan.return_value = (None,obs)
        pilot.shop.freeze_state.return_value = False
        pilot.action("scan")
        self.assertIn("锡人",emit.call_args.args[0]["reviewFreeze"])
        self.assertIsNone(pilot.shop_warning)
        self.assertIsNone(last_shop_warning(obs,True))
        self.assertIsNone(last_shop_warning(dict(obs,round=15),False))

    def test_never_force_unavailable_or_unhelpful_investors(self):
        for changes in (dict(banned=["老鲤","可露希尔"]), dict(round=11),
                        dict(target="仇白"), dict(benchFull=True),
                        dict(remainingSeconds=2), dict(route="关闭")):
            with self.subTest(changes=changes):
                s = r6(**changes)
                self.assertIsNone(freeze_target(plan(s),s,2))
        s = r6()
        for opts in (dict(autoFreeze=False),dict(dynamicTargets=False),
                     dict(weights={"锡人":0}),dict(risk="高危")):
            with self.subTest(opts=opts):
                self.assertIsNone(freeze_target(plan(s,**opts),s,2))
        s = r6(coins=3)
        self.assertIsNone(freeze_target(plan(s),s,2))

    def test_different_names_and_last_missing_member(self):
        for held, expected in (("",False),("锡人 山",False),("山 老鲤",True),
                               ("老鲤 山 可露希尔",False)):
            with self.subTest(held=held):
                s = scene(held,"锡人",0,round=11)
                got = freeze_target(plan(s,risk="宽裕"),s,2)
                self.assertEqual(bool(got),expected)
                if expected:
                    self.assertIn("可开三投资人",got["why"])


if __name__ == "__main__":
    unittest.main()
