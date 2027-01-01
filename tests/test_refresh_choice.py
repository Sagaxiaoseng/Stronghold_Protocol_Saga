"""不启动 Maa，覆盖经济重算、双帧、跨批次和免费刷新回执。"""
import tempfile
import unittest
from unittest.mock import Mock, patch

from stronghold.live.roll_runner import RollSession
from stronghold.market import refresh_choice
from stronghold.market.batch import batch_order
from stronghold.market.roll_policy import confirmed, prepare
from tests.test_auto_batch import state, unit, view


def scene(coins=11, upgrade=4):
    s = dict(state(), round=6, level=2, coins=coins, upgradeCost=upgrade, route="炎灵巧",
             roster=[unit(1,"陨星",slot=1),unit(2,"镜匠",slot=2)])
    order = batch_order(s, dict(weights={"风絮":100,"灰喉":0,"野鬃":0,"随身身份牌":0},
                                risk="宽裕",floor=2))
    obs = view(s, ["随身身份牌","灰喉","野鬃","灰喉","野鬃"])
    return s, order, obs


class Compare(unittest.TestCase):
    def test_upgrade_instead_of_roll_and_no_double_computation(self):
        s, order, a = scene()
        p = prepare(s, order)
        with patch.object(refresh_choice, "evaluate", wraps=refresh_choice.evaluate) as run:
            self.assertEqual(confirmed(p,a,dict(a,coins=10),0)["op"],"review")
            run.assert_not_called()
            d = confirmed(p,a,a,0)
            run.assert_called_once()
        self.assertEqual(d["op"], "review")
        row = d["economyCheck"]
        self.assertEqual((row["action"],row["upgrade"]["level"],row["upgrade"]["cost"]),("upgrade",3,4))
        self.assertGreater(row["upgrade"]["value"],row["roll"]["value"])
        self.assertIsNone(row["buy"])

    def test_no_guessing_upgrade_or_spending_reserve(self):
        for price, reserve in [(None,0),(4,8)]:
            s, order, a = scene(upgrade=price)
            p = prepare(s,dict(order,reserve=reserve))
            row = confirmed(p,a,a,0)["economyCheck"]
            self.assertIsNone(row["upgrade"])
            self.assertNotEqual(row["action"],"upgrade")
            self.assertEqual(row["reserve"],reserve)

    def test_changed_shop_and_wallet_keep_slots_and_respect_veto(self):
        s, order, _ = scene(7,6)
        s["round"]=order["round"]=5
        a = view(s,["随身身份牌","灰喉","-","灰喉","云迹"],coins=6)
        for veto in (False,True):
            if veto:
                order["weights"]["云迹"]=0
            p = dict(prepare(s,order),coins=6,dryRolls=1)
            d = confirmed(p,a,a,1)
            check = d["economyCheck"]
            self.assertEqual(check["coins"],6)
            self.assertIsNone(check["upgrade"])
            if veto:
                self.assertIsNone(check["buy"])
                self.assertNotIn("name",d)
            else:
                self.assertEqual((d["op"],check["action"],d["slot"],d["name"]),("review","buy",5,"云迹"))

    def test_budget_counts_paid_and_free_separately(self):
        s, order, a = scene(upgrade=None)
        p = prepare(s,order)
        for dry,free,depth in ((0,0,3),(2,0,1),(3,0,0),(3,1,1)):
            d = confirmed(dict(p,dryRolls=dry,free=free),a,a,0)
            self.assertEqual(d["economyCheck"]["roll"]["depth"],depth)
            if free:
                self.assertEqual((d["op"],d["cost"]),("roll",0))
            elif dry==3:
                self.assertEqual(d["economyCheck"]["action"],"pause")

    def test_streak_is_not_reset_by_a_new_order(self):
        s, order, a = scene(upgrade=None)
        with tempfile.TemporaryDirectory() as folder:
            run=RollSession(None,self.fail,lambda:True,folder)
            run.scan=lambda:(None,a)
            run.price=lambda f,d,k:d["cost"]
            run.run(s,dict(order,batch=False,rolls=0))
            run.dry_rolls=3
            d=run.run(s,dict(order,batch=False))
            self.assertEqual(d["economyCheck"]["action"],"pause")
            run.run(dict(s,round=7),dict(order,round=7,batch=False,rolls=0))
            self.assertEqual(run.dry_rolls,0)

    def test_rebate_after_verified_paid_refresh_only(self):
        s=state()
        order=batch_order(s,dict(weights={"镜匠":100,"野鬃":0,"灰喉":0,"随身身份牌":0},
                                 maxBuys=1,rolls=2,floor=0,autoFreeze=False))
        a=view(s,["随身身份牌","野鬃","灰喉","野鬃"])
        b=view(s,["随身身份牌","灰喉","野鬃","灰喉"],coins=3)
        c=view(s,["随身身份牌","野鬃","野鬃","灰喉"],coins=3)
        with tempfile.TemporaryDirectory() as folder, patch("stronghold.live.roll_runner.time.sleep"), \
             patch("stronghold.live.trade_receipt.open_slots",return_value=set()), \
             patch("stronghold.live.roll_runner.prepare",return_value=dict(prepare(s,order),rebate=.3)):
            clicks=Mock()
            run=RollSession(None,clicks,lambda:True,folder)
            run.scan=Mock(side_effect=[(None,x) for x in (a,a,b,b,c,c)])
            run.freeze_state=lambda f:False
            run.price=Mock(side_effect=[1,1,0,0])
            result=run.run(s,order)
            self.assertEqual((clicks.call_count,result["verifiedRefresh"],run.dry_rolls),(2,2,1))
            self.assertEqual((result["free"],result["c"]),(0,3))

    def test_free_never_turns_into_an_unapproved_charge(self):
        s,order,a=scene(upgrade=None)
        with tempfile.TemporaryDirectory() as folder:
            run=RollSession(None,self.fail,lambda:True,folder)
            run.scan=lambda:(None,a)
            run.price=lambda f,d,n:1
            result=run.run(s,dict(order,free=1,batch=False))
            self.assertIn("费用未核实",result["why"])
            self.assertEqual(run.dry_rolls,0)
