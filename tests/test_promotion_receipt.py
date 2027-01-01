"""满仓第三张和三选一均使用正式批次代码。回执失败不得重试购买。"""
import tempfile
import unittest
from unittest.mock import Mock, patch

from stronghold.live.roll_runner import RollSession, center
from stronghold.market.promotion import capacity, reward_choice
from stronghold.market.roll_policy import prepare, confirmed
from tests.test_auto_batch import unit, view
from tests.test_auto_purchase import full_scene


def bison():
    state,order,_=full_scene()
    state["roster"][2].update(pos=[4,3],slot=None)
    state["roster"].extend([unit(11,"深巡",[4,2]),unit(12,"陨星",slot=3)])
    order.update(weights={"拜松":96,"随身身份牌":0})
    store=["随身身份牌","拜松","灰喉","拜松","野鬃"]
    return state,order,store


class Promotion(unittest.TestCase):
    def test_opening_merge_requires_coverage_money_and_high_priority(self):
        from stronghold.market.promotion import promotion
        from tests.test_auto_batch import state, unit
        names=("卡达","摆渡人","拜松","镜匠","镜匠","野鬃","深巡","伊桑")
        places=([5,2],[5,3],[3,2],[7,1],[6,1],[3,1],[5,4],[5,1])
        s=dict(state(),actualDifficulty=20,map="m05",round=5,level=3,coins=10,
               roster=[unit(i+1,n,places[i]) for i,n in enumerate(names)])
        order=dict(batch=True,autoEconomy=True,autoMerge=True,weights={"镜匠":100},
                   round=5,low=61,high=72,floor=0,rolls=2,free=0)
        p=prepare(s,order)
        p["combat"]=dict(p["combat"],verdict="临界")
        card=p["table"]["镜匠"]
        self.assertEqual(promotion(p,card)["field"],2)
        for overrides in (dict(coins=5),dict(combat=dict(verdict="高危")),
                          dict(orders=dict(order,weights={"镜匠":82})),
                          dict(orders=dict(order,reserve=6)),dict(round=6)):
            self.assertIsNone(promotion(dict(p,**overrides),card))
        p["economyState"]["roster"][0].update(name="拜松")
        self.assertIsNone(promotion(p,card))

    def test_confirmed_target_triple_can_win_a_close_comparison_only_if_funded(self):
        from stronghold.market.auto_purchase import direct
        from stronghold.market.offer_value import GOLD
        s,o,store=bison()
        p=prepare(s,o)
        a=view(s,store,frozen=False)
        d=confirmed(p,a,a,0)
        t=dict(name="拜松",slot=d["slot"],cost=d["cost"],value=16)
        q=dict(reserve=0,advice="buy",roll={"value":16},upgrade=None)
        p["coins"]=10
        p["orders"].update(floor=0,weights={"拜松":100})
        c=dict(p["table"]["拜松"],slot=d["slot"])
        p["table"]["拜松"]=dict(c,model=98,score=89)
        result=direct(p,store,t,[t],q,candidate=c)
        self.assertEqual(result["op"],"buy")
        self.assertLessEqual(result["economyCheck"]["margin"],1.5*GOLD)
        for changed in (dict(q,advice="roll"),dict(q,reserve=9),dict(q,roll={"value":20})):
            self.assertIsNone(direct(p,store,t,[t],changed,candidate=c))
        p["table"]["拜松"]["lineup"]={"rewardOnly":True}
        self.assertIsNone(direct(p,store,t,[t],q,candidate=c))

    def test_space_for_reward(self):
        s,o,store=bison()
        a=view(s,store,frozen=False)
        d=confirmed(prepare(s,o),a,a,0)
        self.assertEqual((d["op"],d["name"],d["slot"]),("buy","拜松",2))
        self.assertNotIn("spaceSale",d)
        self.assertEqual(d["promotion"]["room"],1)
        # 两人都在场上不会腾出整备区，新来的奖励仍需要一格。
        s["roster"][3].update(pos=[3,3],slot=None)
        s["roster"].append(unit(15,"芬",slot=4))
        self.assertEqual(capacity(s["roster"],"拜松")["room"],0)
        s["roster"][3]["elite"]=True
        self.assertIsNone(capacity(s["roster"],"拜松"))

    def test_refuse_protected_triple_or_inconsistent_read(self):
        s,o,store=bison()
        a=view(s,store,frozen=False)
        for order in (dict(o,autoMerge=False),dict(o,weights={"拜松":0}),dict(o,autoEconomy=False)):
            self.assertFalse(confirmed(prepare(s,order),a,a,0).get("promotion"))
        p=prepare(s,o)
        for b in (dict(a,remaining=2),dict(a,issues=["?"]),dict(a,coins=8),dict(a,frozen=True)):
            self.assertEqual(confirmed(p,a,b,0)["op"],"review")
        s["roster"][2]["equipment"]=["精准狙击镜"]
        self.assertFalse(confirmed(prepare(s,o),a,a,0).get("promotion"))

    def test_reward_uses_actual_tier_and_veto(self):
        s,o,cards=bison()
        a=view(s,cards,frozen=False)
        p=prepare(s,o)
        d=confirmed(p,a,a,0)
        self.assertEqual(reward_choice(p,d,["余","W","风絮"])["op"],"review")
        self.assertEqual(reward_choice(p,d,["余","余","余"])["name"],"余")
        p["orders"]["weights"]["余"]=0
        self.assertEqual(reward_choice(p,d,["余","余","余"])["op"],"review")

    def execute(self,mode):
        s,o,cards=bison()
        a=view(s,cards)
        b=view(s,["-","-","余","W","森蚺"],coins=8)
        c=view(s,[cards[0],"-",*cards[2:]],coins=8)
        before=set(range(1,11))
        after=before-{4}
        if mode=="coins":b["coins"]=9
        if mode=="tier":b["store"][2]["name"]="风絮"
        if mode=="store":c["store"][3]={"kind":"empty"}
        if mode=="time":s["remainingSeconds"]=9
        tap=Mock()
        with tempfile.TemporaryDirectory() as root, patch("stronghold.live.roll_runner.time.sleep"), \
             patch("stronghold.live.trade_receipt.open_slots",side_effect=lambda f,r:f), \
             patch("stronghold.live.trade_receipt.sell_existing",side_effect=AssertionError):
            run=RollSession(None,tap,lambda:True,root,confirm_purchase=Mock())
            run.price=lambda f,d,n:d["cost"]
            run.freeze_state=lambda f:False
            run.select_purchase=lambda x:before
            run.selected_target=lambda f,n:n!="余" or mode!="detail"
            run.reward_screen=lambda f,obs:"reward" if obs is b and mode!="overlay" else "shop"
            run.scan=Mock(side_effect=[(before,a)]*2+[(after,b)]*(4 if mode in ("coins","overlay") else 2)
                          +[(before,c)]*4)
            result=run.run(s,o)
            self.assertIsNone(run.latest)
            return result,[(m.args[1],m.args[2]) for m in tap.call_args_list]

    def test_original_shop_restored_no_stale_snapshot(self):
        result,clicks=self.execute("ok")
        self.assertTrue(result["verified"])
        self.assertEqual((result["reward"]["name"],result["rewardSlot"]),("余",4))
        self.assertEqual(clicks,[(center(5,k),y) for k in (2,3) for y in (610,675)])

    def test_no_retry_or_stale_click(self):
        for mode,count in (("time",0),("coins",2),("tier",2),("overlay",2),("detail",3),("store",4)):
            with self.subTest(mode=mode):
                result,clicks=self.execute(mode)
                self.assertEqual((result["op"],len(clicks)),("review",count))
