import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock,patch

from stronghold.live.pilot import Pilot
from stronghold.live.roll_runner import RollSession
from stronghold.market.batch import batch_order,canonical
from stronghold.market.roll_policy import confirmed,prepare


def unit(i,name,pos=None,slot=None,elite=False):
    return dict(uid=i,name=name,pos=pos,slot=slot,facing="右",elite=elite,equipment=[])


def state():
    return dict(bans=[],custom={},protocol="小贾斯汀",map="m03",mode="个人20",actualDifficulty=16,
                types=[],route="自动",layers={},roster=[],life=23,hires=0,round=1,level=1,coins=4)


def view(s,cards,**fields):
    obs={k:s[k] for k in ("round","level","life","coins","actualDifficulty")}
    obs.update(screen="shop",remaining=8-sum(bool(u["pos"]) for u in s["roster"]),issues=[],
               store=[dict(name=n,kind="operator" if i else "equipment",score=.98)
                      if n!="-" else dict(kind="empty") for i,n in enumerate(cards)])
    obs.update(fields)
    return obs


def yan():
    entries=[("陨星",[5,4]),("风絮",[3,3]),("镜匠",[3,4]),("山",5),("仇白",[3,2]),
             ("波登可",[4,4]),("诗怀雅",7),("W",[3,1]),("锡人",9),("Mon3tr",10),
             ("余",[5,3]),("赤刃明霄陈",[4,3]),("塞雷娅",8)]
    roster=[unit(i,n,p if isinstance(p,list) else None,p if isinstance(p,int) else None,i<=3)
            for i,(n,p) in enumerate(entries,1)]
    return dict(state(),map="m05",route="炎灵巧",actualDifficulty=20,boss="boss_2",life=17,
                coins=6,level=5,round=10,custom={"赤刃明霄陈":5,"莫菲丝":5},types=["元素","频次"],
                layers={"灵巧":53,"炎":38,"聚合":36,"迅捷":56,"投资人":4},
                bans="阿戈尔 谢拉格 伊比利亚 莱塔尼亚 乌萨斯 灵巧 助力 远见 突袭 聚合".split(),roster=roster)


class AutoBatch(unittest.TestCase):
    def setUp(self):
        self.folder=tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.s=state()
        self.order=batch_order(self.s,dict(weights={"镜匠":100,"拉普兰德":100,"野鬃":5,
                                                   "灰喉":5,"随身身份牌":0},maxBuys=2))
        self.a=view(self.s,["随身身份牌","镜匠","灰喉","拉普兰德"])
        self.b=view(self.s,["随身身份牌","-","灰喉","拉普兰德"],coins=2)
        self.c=view(self.s,["随身身份牌","-","灰喉","-"],coins=0)
        self.click=Mock()
        self.rs=RollSession(Mock(),self.click,lambda:True,self.folder.name)
        self.rs.price=lambda f,d,n:d["cost"]
        self.rs.freeze_state=lambda f:False
        for name,kw in [("stronghold.live.trade_receipt.open_slots",dict(side_effect=lambda f,r:f)),
                        ("stronghold.live.roll_runner.time.sleep",{})]:
            ctx=patch(name,**kw)
            ctx.start()
            self.addCleanup(ctx.stop)

    def test_alias_veto_and_limits(self):
        o=batch_order(self.s,dict(weights={"狙击镜":0,"华法林":92},maxTrades=0,high=92,rolls=0))
        self.assertEqual((o["high"],o["rolls"],o["maxTrades"]),(92,0,0))
        self.assertEqual(o["weights"],{"精准狙击镜":0,"华法琳":92})
        prepare(self.s,o)
        with self.assertRaises(ValueError):
            canonical(dict(weights={"塞雷亚":98,"塞雷娅":0}))
        for args in (dict(weights={}),dict(weights={"野鬃":100},maxTrades=-1)):
            with self.assertRaises(ValueError):
                batch_order(self.s,args)

    def test_two_receipts_rebuild_verified_roster(self):
        self.rs.scan=Mock(side_effect=[(set(),self.a)]*2+[({4},self.b)]*3+[({4,6},self.c)])
        r=self.rs.run(self.s,self.order)
        self.assertTrue(r["verified"])
        self.assertEqual(self.click.call_count,4)
        self.assertEqual(r["purchases"],["镜匠","拉普兰德"])
        self.assertEqual([u["slot"] for u in self.rs.latest["roster"]],[4,6])
        self.assertEqual(self.rs.latest["coins"],0)
        self.assertEqual(self.rs.latest["hires"],2)
        self.assertEqual(self.rs.latest["layers"].get("叙拉古"),3)

    def test_short_budget_or_skill_stop_before_buy(self):
        self.rs.scan=Mock(return_value=(set(),self.a))
        report=self.rs.run(dict(self.s,remainingSeconds=1),self.order)
        self.assertEqual(report["op"],"review")
        self.assertIn("剩余时间",report["why"])
        self.click.assert_not_called()

    def test_unknown_new_slot_stops_without_retry(self):
        self.rs.scan=Mock(side_effect=[(set(),self.a)]*2+[({4,8},self.b)])
        result=self.rs.run(self.s,self.order)
        self.assertEqual((result["op"],self.click.call_count),("review",2))
        self.assertIsNone(self.rs.latest)

    def test_guarded_before_input(self):
        low=dict(self.a,store=[dict(c,score=.55) for c in self.a["store"]])
        for img,obs,frozen in [({3},self.a,False),(set(),low,False),(set(),self.a,None),
                              (set(),self.a,True),(set(),dict(self.a,protocolSkill="lit"),False),
                              (set(),dict(self.a,issues=["缺字"]),False)]:
            with self.subTest(image=img,frozen=frozen):
                self.rs.scan=Mock(return_value=(img,obs))
                self.rs.freeze_state=lambda f:frozen
                r=self.rs.run(self.s,self.order)
                self.assertIn(r["op"],("review","stop"))
                self.click.assert_not_called()

    def test_tight_cash_cycle_gives_one_hire_and_does_not_keep_the_unit(self):
        s=dict(yan(),coins=2)
        cards=["阿戈尔重刃","斥罪","远牙","野鬃","安洁莉娜","星极"]
        obs=view(s,cards)
        o=batch_order(s,dict(weights={"风絮":95},maxBuys=1,floor=0))
        before={5,7,8,9,10}
        cards[3]="-"
        post=view(s,cards,coins=0)
        self.rs.scan=Mock(side_effect=[(before,obs)]*2+[(before|{4},post)])
        with patch("stronghold.live.trade_receipt.sell_fresh",return_value=dict(post,coins=1)) as sell:
            result=self.rs.run(s,o)
            sell.assert_called_once()
        self.assertEqual(result["cycled"],["野鬃"])
        self.assertEqual((self.rs.latest["coins"],self.rs.latest["hires"]),(1,1))
        self.assertEqual(s["roster"],self.rs.latest["roster"])
        self.assertEqual(s["layers"],self.rs.latest["layers"])

    def test_pair_on_same_screen_needs_two_receipts_and_no_sale(self):
        for name,cost in (("至简",1),("真理",1),("拜松",2)):
            with self.subTest(name=name):
                s=dict(yan(),bans=[],coins=10)
                o=batch_order(s,dict(weights={"风絮":95},maxBuys=2))
                cards=["阿戈尔重刃",name,name,"-","-","-"]
                before={5,7,8,9,10}
                start=view(s,cards)
                cards[1]="-"
                first=view(s,cards,coins=10-cost)
                cards[2]="-"
                second=view(s,cards,coins=10-2*cost)
                self.rs.scan=Mock(side_effect=[(before,start)]*2+[(before|{4},first)]*3+[(before|{4,6},second)])
                with patch("stronghold.live.trade_receipt.sell_fresh") as sell:
                    result=self.rs.run(s,o)
                    sell.assert_not_called()
                self.assertEqual(result["purchases"],[name,name])
                self.assertEqual(result["cycled"],[])
                final=self.rs.latest
                self.assertEqual([u["slot"] for u in final["roster"] if u["name"]==name],[4,6])
                self.assertEqual((final["coins"],final["hires"]),(10-2*cost,2))
                self.assertEqual(final["layers"]["炎"],42 if name=="拜松" else 38)

    def test_no_sale_for_high_weight_or_disabled_trade(self):
        s=yan()
        obs=view(s,["阿戈尔重刃","斥罪","远牙","野鬃","安洁莉娜","星极"])
        for kw in ({"maxTrades":0},{"weights":{"野鬃":96}},{"dynamicTargets":False},
                   {"floor":5},{"weights":{"野鬃":0}}):
            order=dict(weights={"风絮":95})
            order.update(kw)
            p=prepare(s,batch_order(s,order))
            self.assertFalse(confirmed(p,obs,obs,0).get("cycle"))

    def test_high_weight_low_cost_stacking_can_be_retained(self):
        s=dict(yan(),bans=[],coins=10)
        for name,weight in (("至简",83),("拜松",75)):
            o=batch_order(s,dict(weights={"风絮":95,name:weight}))
            obs=view(s,["阿戈尔重刃",name,name,"-","-","-"])
            d=confirmed(prepare(s,o),obs,obs,0)
            self.assertEqual((d["op"],d.get("retainHire")),("buy",True))
            self.assertFalse(d.get("cycle"))

    def test_two_wendys_cycle_one_at_a_time(self):
        s=dict(yan(),bans=[],coins=10)
        o=batch_order(s,dict(weights={"风絮":95},cycleTargets=["温蒂"],maxBuys=2))
        before={5,7,8,9,10}
        a=view(s,["阿戈尔重刃","温蒂","温蒂","-","-","-"])
        b=view(s,["阿戈尔重刃","-","温蒂","-","-","-"])
        c=view(s,["阿戈尔重刃","-","-","-","-","-"])
        self.rs.scan=Mock(side_effect=[(before,a)]*2+[(before|{4},dict(b,coins=7))]
                         +[(before,b)]*2+[(before|{4},dict(c,coins=7))])
        with patch("stronghold.live.trade_receipt.sell_fresh",side_effect=[b,c]) as sell:
            report=self.rs.run(s,o)
        self.assertEqual([call.args[2]["slot"] for call in sell.call_args_list],[2,3])
        self.assertEqual(report["cycled"],["温蒂","温蒂"])
        self.assertEqual((self.rs.latest["coins"],self.rs.latest["hires"]),(10,2))
        self.assertEqual(s["roster"],self.rs.latest["roster"])

    def test_auto_place_requires_final_shop_and_never_runs_after_review(self):
        p=object.__new__(Pilot)
        p.work=Path(self.folder.name).resolve()
        p.records=p.work/"记录"
        p.records.mkdir()
        p.before_input=Mock()
        p.map_profile={}
        p.shop=Mock(latest=None)
        p.shop.run.return_value={"op":"review"}
        f=p.work/"plan.json"
        (p.work/"state.json").write_text(json.dumps(self.s),encoding="utf8")
        order=dict(weights={"镜匠":100})
        f.write_text(json.dumps(dict(state="state.json",order=order)),encoding="utf8")
        with patch("stronghold.live.pilot.emit"),patch("stronghold.live.auto_place.execute") as do:
            with self.assertRaises(ValueError):
                p.action("auto place")
            self.assertTrue(f.exists())
            p.shop.run.assert_not_called()
            order["lastShop"]=True
            for success in (False,True):
                f.write_text(json.dumps(dict(state="state.json",order=order)),encoding="utf8")
                if success:
                    p.shop.latest=self.s
                    p.shop.run.return_value={"op":"stop"}
                p.action("auto place")
                self.assertEqual(do.call_count,int(success))
        self.assertIsNone(p.auto_state)

    def test_alias_and_current_checkpoint_are_one_shot(self):
        p=object.__new__(Pilot)
        p.work=Path(self.folder.name).resolve()
        p.records=p.work/"记录"
        p.records.mkdir()
        p.before_input=Mock()
        p.map_profile={}
        p.shop=Mock(latest=self.s)
        p.shop.run.return_value={"op":"stop"}
        f=p.work/"plan.json"
        f.write_text(json.dumps(dict(state=self.s,order=dict(weights={"华法林":99}))),encoding="utf8")
        with patch("stronghold.live.pilot.emit"),patch("stronghold.live.auto_place.execute") as do:
            p.action("auto")
            self.assertTrue(p.shop.run.call_args.args[1]["batch"])
            self.assertFalse(f.exists())
            self.assertTrue((p.work/"auto_state.json").exists())
            p.action("autoplace auto")
            do.assert_called_once()
            with self.assertRaises(ValueError):
                p.action("autoplace auto")
