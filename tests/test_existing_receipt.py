"""满整备区换牌的模拟回执。使用合成角标和 OCR 输入，绝不连接游戏。"""
from copy import deepcopy
from unittest import TestCase
from unittest.mock import Mock, patch

from stronghold.live.trade_receipt import sell_existing
from tests.test_trade_receipt import bench, labels
from tests.test_roll_recovery import shop


class ExistingReceipt(TestCase):
    def setUp(self):
        quiet=patch("stronghold.live.trade_receipt.time.sleep")
        quiet.start()
        self.addCleanup(quiet.stop)
        names="余 山 幽灵鲨 云迹 陨星 镜匠 卡达 风絮 艾丝黛尔 拜松".split()
        roster=[dict(uid=i+100,name=n,slot=i,pos=None,elite=False,equipment=[])
                for i,n in enumerate(names,1)]
        self.state=dict(round=12,life=17,actualDifficulty=20,level=5,coins=3,roster=roster)
        self.buy=dict(op="buy",kind="unit",name="仇白",slot=3,cost=4,
                      spaceSale=dict(uid=109,name="艾丝黛尔",slot=9,refund=1))
        self.post=shop(self.state,"- - 仇白 云迹 余 山".split(),frozen=False)
        full=set(range(1,11))
        free=full-{9}
        self.original=bench(full,opened=True)
        self.closed=bench(full)
        self.removed=bench(free)
        self.reopened=bench(free,opened=True)
        self.panel=bench(())
        self.panel[335:338,10:275,0]=240

    def session(self):
        s=Mock()
        paid=self.state["coins"]+self.buy["spaceSale"]["refund"]
        scans=[(self.original,self.post)]
        for img,gold in ((self.closed,3),(self.removed,paid)):
            scans.extend((img,dict(self.post,screen="shopClosed",coins=gold)) for _ in range(2))
        scans.extend((self.reopened,dict(self.post,coins=paid)) for _ in range(2))
        s.scan.side_effect=scans
        s.price.return_value=self.buy["cost"]
        s.freeze_state.return_value=False
        s.reader.capture.side_effect=[self.panel,self.panel]
        s.reader.line.side_effect=self.readings()*2
        return s

    def readings(self,**kw):
        sale=self.buy["spaceSale"]
        fields=dict(name=sale["name"],price="+"+str(sale["refund"]))
        fields.update(kw)
        return labels(**fields)+[(sale["name"],.99),("",.99),("",.99)]

    def sell(self,s,**kw):
        return sell_existing(s,self.state,dict(self.buy,**kw),self.original,self.post)

    def test_two_readings_return_shop_only_after_exact_refund(self):
        for n,refund in (("艾丝黛尔",1),("温蒂",3),("海沫",4)):
            self.state["roster"][8].update(name=n,sellPrice=refund)
            self.buy["spaceSale"].update(name=n,refund=refund)
            s=self.session()
            result=self.sell(s)
            self.assertEqual(result,dict(self.post,coins=3+refund))
            self.assertEqual([c.args[1:] for c in s.click.call_args_list],
                             [(1073,674),(856,574),(575,286),(1073,674)])
            self.assertEqual((s.scan.call_count,s.reader.capture.call_count),(7,2))
            self.assertEqual(self.state["coins"],3)
            self.assertEqual(len(self.state["roster"]),10)
            s.log.assert_called_once_with(sold=n,uid=109,slot=9,refund=refund,
                                          forBuy="仇白",verified=True,post=result)

    def test_verified_funding_requires_a_real_shortage_and_matches_sale_rows(self):
        self.state["roster"].pop()
        self.original=bench(set(range(1,10)),opened=True)
        self.closed=bench(set(range(1,10)))
        self.removed=bench(set(range(1,9)))
        self.reopened=bench(set(range(1,9)),opened=True)
        sale=self.buy["spaceSale"]
        sale.update(funding=True,remainingSales=[],reserve=0)
        self.buy["salePlan"]=dict(buy="仇白",worth=True,lost=[],sell=[dict(sale)])
        s=self.session()
        self.assertEqual(self.sell(s)["coins"],4)
        self.assertEqual(s.click.call_count,4)
        for change in (dict(salePlan={}),dict(cost=3),dict(spaceSale=dict(sale,remainingSales=[108]))):
            s=self.session()
            with self.assertRaises(ValueError):
                self.sell(s,**change)
            s.click.assert_not_called()

    def test_unconfirmed_roster_never_closes_shop(self):
        initial=deepcopy(self.state)
        for index,change in [(8,dict(uid=108)),(0,dict(name="艾丝黛尔")),(8,dict(slot=7)),
                             (8,dict(pos=[2,1])),(8,dict(elite=True)),(8,dict(elite=None)),
                             (8,dict(copies=2)),(8,dict(keep=True)),(8,dict(primary=True)),
                             (8,dict(equipment=["精准狙击镜"])),(8,dict(extraBond="炎"))]:
            self.state=deepcopy(initial)
            self.state["roster"][index].update(change)
            s=self.session()
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.sell(s)
            s.click.assert_not_called()
        self.state=deepcopy(initial)
        self.state["roster"].pop()
        s=self.session()
        with self.assertRaises(ValueError):
            self.sell(s)
        s.click.assert_not_called()

    def test_old_plan_and_wrong_price_never_close_shop(self):
        sale=self.buy["spaceSale"]
        for bad in (dict(slot=4),dict(kind="gear"),dict(name="山"),dict(merge=True),dict(cycle=True),
                    dict(cost=5),dict(spaceSale=dict(sale,refund=2)),dict(spaceSale=dict(sale,slot=8)),
                    dict(spaceSale=dict(sale,uid=110)),dict(spaceSale=dict(sale,name="余"))):
            s=self.session()
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.sell(s,**bad)
            s.click.assert_not_called()
        s=self.session()
        s.price.side_effect=[4,3]
        with self.assertRaises(ValueError):
            self.sell(s)
        s.click.assert_not_called()
        s=self.session()
        s.freeze_state.side_effect=[False,True]
        with self.assertRaises(ValueError):
            self.sell(s)
        s.click.assert_not_called()

    def test_second_detail_must_match_name_round_price_and_empty_gear(self):
        wrong_gear=self.readings()
        wrong_gear[-1]=("精准狙击镜",.99)
        for failed in (self.readings(name="山"), self.readings(r="13"),self.readings(price="+2"),
                       self.readings(button="其他"),self.readings(gold="2"),wrong_gear):
            s=self.session()
            s.reader.line.side_effect=self.readings()+failed
            with self.assertRaises(ValueError):
                self.sell(s)
            self.assertEqual(s.click.call_count,2)
            s.log.assert_not_called()

    def test_moved_slot_and_uncertain_sale_do_not_repeat(self):
        changed=deepcopy(self.post["store"])
        changed[2]["name"]="伊桑"
        for index,frame,kw in ((0,None,dict(store=changed)),(0,None,dict(issues=["未核实"])),
                               (2,self.removed,{}),(3,self.closed,{}),(4,None,dict(coins=3)),
                               (5,None,dict(remaining=2)),(6,None,dict(store=changed)),
                               (6,self.original,{}),(6,None,dict(coinSlots=[4]))):
            s=self.session()
            reads=list(s.scan.side_effect)
            old,obs=reads[index]
            reads[index]=(old if frame is None else frame,dict(obs,**kw))
            s.scan.side_effect=reads
            with self.subTest(index=index,change=kw), self.assertRaises(ValueError):
                self.sell(s)
            self.assertEqual(sum(c.args[1:]==(575,286) for c in s.click.call_args_list),int(index>=3))
            s.log.assert_not_called()
