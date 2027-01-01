"""使用真实评分和 RollSession，输入为合成的双帧商店与回执。"""
import tempfile
import unittest
from unittest.mock import Mock, patch

from stronghold.live.roll_runner import RollSession, center
from stronghold.market.auto_purchase import direct, space_options
from stronghold.market.batch import batch_order
from stronghold.market.roll_policy import confirmed, prepare
from tests.test_auto_batch import state, unit, view


def r7():
    names="拉普兰德 霜叶 陨星 镜匠 乌啾 卡达 空弦 忍冬 风絮 仇白 截云".split()
    pos=[9,23,12,32,13,8,21,10,33,43,22]
    roster=[unit(i,name,list(divmod(loc,10)) if loc>10 else None,
                 loc if loc<=10 else None,i in (2,9))
            for i,(name,loc) in enumerate(zip(names,pos),1)]
    s=dict(state(),actualDifficulty=20,round=7,life=23,coins=1,level=4,upgradeCost=12,
           map="m04",route="炎灵巧",roster=roster,types=["飞行","复苏"],
           custom={"赤刃明霄陈":5},layers={"灵巧":37,"炎":24,"聚合":20,"精准":11},
           bans="卡西米尔 谢拉格 莱塔尼亚 阿戈尔 维多利亚 助力 远见 突袭 不屈 奥术".split())
    o=batch_order(s,dict(weights={"卡达":0,"忍冬":0,"华法琳":98,"拉普兰德":0},
                         high=76,rolls=0,floor=0,maxBuys=1,autoFreeze=False))
    a=view(s,"见钱眼开玩偶 奥尔佳 华法琳 斥罪 旅骨 星源".split(),frozen=False)
    return s,o,a


def full_scene(qty=10):
    pool="伺夜 海沫 拜松 拜松 忍冬 忍冬 华法琳 云迹 空弦 霜叶".split()
    s=dict(state(),round=7,level=3,coins=10,upgradeCost=8,route="炎灵巧",
           roster=[unit(i,n,slot=i) for i,n in enumerate(pool[:qty],1)])
    order=batch_order(s,dict(weights={"风絮":100,"灰喉":0,"野鬃":0,"随身身份牌":0},
                             risk="宽裕",floor=2,maxBuys=1))
    return s,order,view(s,["随身身份牌","灰喉","风絮","灰喉","野鬃"])


class AutoPurchase(unittest.TestCase):
    def test_r7_funds_one_target_with_two_verified_singles(self):
        from stronghold.live.bench_sale import eligible
        s,o,a=r7()
        self.assertEqual([u["name"] for u in eligible(s,[6,8])],["卡达","忍冬"])
        b,c=dict(a,coins=2),dict(a,coins=3)
        paid=view(s,"见钱眼开玩偶 奥尔佳 - 斥罪 旅骨 星源".split(),coins=0)
        with tempfile.TemporaryDirectory() as root, patch("stronghold.live.roll_runner.time.sleep"), \
             patch("stronghold.live.trade_receipt.open_slots",side_effect=lambda f,r:f), \
             patch("stronghold.live.trade_receipt.sell_existing",side_effect=[b,c]) as sell:
            tap=Mock()
            run=RollSession(None,tap,lambda:True,root)
            run.price=lambda f,d,n:d["cost"]
            run.freeze_state=lambda f:False
            run.select_purchase=lambda x:{9}
            run.scan=Mock(side_effect=[({8,9,10},a)]*2+[({9,10},b)]*2+[({9},c)]*2+[({9,10},paid)])
            report=run.run(s,o)
        self.assertEqual([x.args[2]["spaceSale"]["uid"] for x in sell.call_args_list],[6,8])
        self.assertEqual(report["purchases"],["华法琳"])
        self.assertEqual((tap.call_count,report["c"]),(2,0))
        self.assertEqual({u["name"] for u in run.latest["roster"] if not u["pos"]},{"拉普兰德","华法琳"})

    def test_r7_never_bypasses_disabled_funding_or_breaks_a_pair(self):
        s,o,a=r7()
        for key in ("autoEconomy","autoSpace"):
            self.assertNotIn("spaceSale",confirmed(prepare(s,dict(o,**{key:False})),a,a,0))
        s["roster"].append(unit(12,"卡达",slot=7))
        s["roster"][0]["keep"]=True
        self.assertNotIn("spaceSale",confirmed(prepare(s,o),a,a,0))

    def test_margin_and_threshold(self):
        s,o,a=full_scene(9)
        p=prepare(s,o)
        result=confirmed(p,a,a,0)
        self.assertTrue(result["economic"])
        self.assertEqual((result["op"],result["name"],result["slot"]),("buy","风絮",3))
        self.assertGreaterEqual(result["economyCheck"]["margin"],3)
        self.assertEqual(confirmed(prepare(s,dict(o,autoEconomy=False)),a,a,0)["op"],"review")
        self.assertNotEqual(confirmed(prepare(s,dict(o,weights={"风絮":0})),a,a,0)["op"],"buy")
        # 明确收益须同时领先其他商品、升本和刷新。
        item=dict(name="风絮",slot=3,cost=3,value=40)
        store=["-","-","风絮","-","霜叶"]
        base=dict(upgrade=None,roll=dict(value=10))
        for check,items in [(dict(base,roll=dict(value=38)),[item]),
                            (dict(base,upgrade=dict(value=38)),[item]),
                            (base,[item,dict(name="霜叶",slot=5,cost=2,value=38)])]:
            self.assertIsNone(direct(p,store,item,items,check))

    def test_protected_and_cross_board_pair(self):
        s,o,a=full_scene()
        s["map"]="m04"
        s["roster"][2].update(pos=[5,3],slot=None)
        s["roster"].append(unit(11,"卡达",slot=3,elite=True))
        s["roster"][1]["equipment"]=["拟态物质"]
        s["roster"][9]["keep"]=True
        p=prepare(s,o)
        self.assertEqual([x["name"] for x in space_options(p)],["伺夜"])
        s["roster"][0]["fixed"]=True
        p=prepare(s,o)
        self.assertFalse(space_options(p))
        a["remaining"]=7
        self.assertEqual(confirmed(p,a,a,0)["op"],"review")
        weak=view(s,["随身身份牌","灰喉","野鬃","灰喉","野鬃"])
        self.assertEqual(confirmed(p,weak,weak,0)["op"],"review")

    def test_group_loss_and_switch(self):
        s,o,a=full_scene()
        p=prepare(s,o)
        self.assertEqual(confirmed(p,a,a,0)["spaceSale"]["name"],"伺夜")
        self.assertNotIn("spaceSale",confirmed(prepare(s,dict(o,autoSpace=False)),a,a,0))
        with patch("stronghold.market.auto_purchase.group_loss",return_value=(1,["灵巧"])):
            self.assertFalse(space_options(p))
        for key in ("autoEconomy","autoSpace"):
            with self.assertRaises(ValueError):
                batch_order(s,dict(o,**{key:1}))

    def test_roll_redirect_requires_a_separate_card_price(self):
        s,o,a=full_scene(9)
        a=view(s,["随身身份牌","灰喉","拉普兰德","灰喉","野鬃"])
        with tempfile.TemporaryDirectory() as root, \
             patch("stronghold.live.trade_receipt.open_slots",return_value=set(range(1,10))):
            run=RollSession(None,self.fail,lambda:True,root)
            run.freeze_state=lambda frame:False
            run.scan=lambda:(None,a)
            # 刷新读到 1 金，转为买入后两帧费用不一致，禁止直接按刷新价格点击。
            run.price=Mock(side_effect=[1,1,2,1])
            r=run.run(s,o)
            self.assertEqual(r["op"],"review")
            self.assertIn("费用未核实",r["why"])
            self.assertEqual([x.args[1]["op"] for x in run.price.call_args_list],["roll","roll","buy","buy"])

    def run_sale(self, *, mode="ok"):
        s,o,a=full_scene()
        before=set(range(1,11))
        sold=before-{1}
        b=dict(a,coins=11)
        changed=view(s,["随身身份牌","灰喉","拉普兰德","灰喉","野鬃"],coins=11)
        c=view(s,["随身身份牌","灰喉","-","灰喉","野鬃"],coins=8)
        tap=Mock()
        with tempfile.TemporaryDirectory() as root, patch("stronghold.live.roll_runner.time.sleep"), \
             patch("stronghold.live.trade_receipt.open_slots",side_effect=lambda f,r:f), \
             patch("stronghold.live.trade_receipt.sell_existing",return_value=b) as sale:
            run=RollSession(None,tap,lambda:True,root)
            run.freeze_state=lambda frame:False
            run.select_purchase=lambda x:sold
            run.price=lambda f,d,n:2 if mode=="wrongPrice" else d["cost"]
            if mode=="uncertain":
                sale.side_effect=ValueError("退款不明")
            if mode=="short":
                s["remainingSeconds"]=8
            if mode=="changed":
                b=changed
            run.scan=Mock(side_effect=[(before,a)]*2+[(sold,b)]*2+[(before,c)])
            report=run.run(s,o)
            return report,sale.call_count,tap,run.latest

    def test_one_verified_sale_then_original_slot(self):
        r,count,tap,latest=self.run_sale()
        self.assertEqual((count,r["op"],r["verified"],r["c"]),(1,"buy",True,8))
        self.assertEqual(r["spaceSales"][0]["name"],"伺夜")
        self.assertEqual([(c.args[1],c.args[2]) for c in tap.call_args_list],[(center(5,3),610),(center(5,3),675)])
        self.assertEqual(latest["hires"],1)
        self.assertEqual(len(latest["roster"]),10)
        self.assertEqual([u["name"] for u in latest["roster"] if u["slot"]==1],["风絮"])

    def test_no_blind_retry_or_misdirected_buy(self):
        for mode,count in [("wrongPrice",0),("short",0),("uncertain",1),("changed",1)]:
            with self.subTest(mode=mode):
                r,sales,tap,latest=self.run_sale(mode=mode)
                self.assertEqual((r["op"],sales,latest),("review",count,None))
                tap.assert_not_called()
