"""按实有普通卡和可支配余额复查 R13 工具牌三连。"""
import unittest

from stronghold.market.economy import evaluate
from stronghold.strategy.ratings import Ratings
from tests.test_economy import SAFE
from tests.test_stack_plan import state


def yan(owned=1,coins=12,level=5,store=None,**kw):
    return state("仇白* 风絮* 华法琳 铃兰 余 塞雷娅 黍 老鲤"+" 山"*owned,
                 route="炎灵巧",round=13,level=level,coins=coins,layers={"炎":287,"灵巧":168},
                 store=store if store is not None else ["山","山"],**kw)


class TripleCost(unittest.TestCase):
    def test_two_shop_slots_are_not_an_owned_pair(self):
        result=evaluate(yan(),SAFE)
        self.assertNotEqual(result["next"].get("name"),"山")
        for offer in result["offers"]:
            t=offer["rating"]["lineup"]["triple"]
            self.assertEqual((t["owned"],t["missing"],t["cost"],t["rewardTier"]),(1,2,6,6))
            self.assertTrue(t["rewardOnly"])
            self.assertIn("6金",offer["defer"])
            self.assertEqual(offer["priority"],0)

    def test_free_second_copy_and_shop_second_copy_have_equal_remaining_cost(self):
        for source in ("电话","商店"):
            s=yan(2,store=["山"])
            s["roster"][-1]["source"]=source
            result=evaluate(s,SAFE)
            offer=result["offers"][0]
            t=offer["rating"]["lineup"]["triple"]
            self.assertEqual((t["owned"],t["missing"],t["cost"]),(2,1,3))
            self.assertTrue(t["rewardOnly"])
            self.assertTrue(60<=offer["priority"]<80)
            self.assertEqual((result["next"]["op"],result["next"]["name"]),("buy","山"))

    def test_tighter_budget_or_lower_reward_protects_main_plan(self):
        for s in (yan(2,coins=3),yan(2,upgradeReserve=7),yan(2,level=4)):
            result=evaluate(s,SAFE)
            t=result["offers"][0]["rating"]["lineup"]["triple"]
            self.assertEqual(t["rewardTier"],s["level"]+1)
            self.assertLess(t["score"],60)
            self.assertNotEqual(result["next"].get("name"),"山")

    def test_priority_is_not_gained_from_a_gold_card_or_lost_by_real_stackers(self):
        s=yan()
        s["roster"].extend([dict(name="山",elite=True,uid=10),dict(name="华法琳",uid=11)])
        q=Ratings(s,SAFE)
        self.assertEqual(q.next_copy("山")["lineup"]["triple"]["cost"],6)
        self.assertFalse(q.next_copy("华法琳")["lineup"]["triple"]["rewardOnly"])

    def test_discounted_price_and_two_copy_upgrade(self):
        s=yan()
        s["roster"].extend([dict(name="空弦",uid=10),dict(name="星极",uid=11)])
        s["layers"]["远见"]=150
        q=Ratings(s,SAFE)
        self.assertEqual(q.next_copy("空弦")["lineup"]["triple"]["cost"],2)
        self.assertEqual(q.next_copy("星极")["lineup"]["triple"]["missing"],1)

    def test_boss_rounds_prioritize_actual_damage_over_random_reward(self):
        for r in (14,15):
            for owned in (1,2):
                s=yan(owned,store=["山","山","赤刃明霄陈"],custom={"赤刃明霄陈":5})
                result=evaluate(dict(s,round=r),SAFE)
                self.assertTrue(result["offers"][0]["rating"]["lineup"]["triple"]["rewardOnly"])
                self.assertEqual(result["next"].get("name"),"赤刃明霄陈")

    def test_investor_before_reward_needs_spare_cash_and_yields_to_chen(self):
        store=["山","凛御银灰"]
        result=evaluate(yan(2,coins=10,store=store),SAFE)
        self.assertEqual(result["fivePlan"]["sequence"],["凛御银灰","山"])
        for s in (yan(2,coins=9,store=store),
                  yan(2,store=store+["赤刃明霄陈"],custom={"赤刃明霄陈":5})):
            result=evaluate(s,SAFE)
            self.assertNotIn("sequence",result["fivePlan"])
            if "赤刃明霄陈" in s["store"]:
                self.assertEqual(result["next"].get("name"),"赤刃明霄陈")
