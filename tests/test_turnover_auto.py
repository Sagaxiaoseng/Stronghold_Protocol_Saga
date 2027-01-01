import unittest
from unittest.mock import Mock,patch
from stronghold.market.batch import batch_order
from stronghold.market.roll_policy import confirmed,prepare,replan_purchase
from stronghold.live.trade_receipt import sell_fresh
from tests.test_auto_batch import yan,view
from tests.test_trade_receipt import bench,labels


class Trading(unittest.TestCase):
    def choice(self,n="温蒂",s=None,**opts):
        s=s or dict(yan(),bans=[],coins=3)
        order=dict(weights={"风絮":95})
        order.update(opts)
        obs=view(s,["阿戈尔重刃","-",n,"-","-","-"])
        p=prepare(s,batch_order(s,order))
        return confirmed(p,obs,obs,0),p

    def test_refund_and_hires(self):
        for name,price in (("温蒂",3),("至简",1),("摆渡人",2)):
            s=dict(yan(),bans=[],coins=price)
            d,p=self.choice(name,s,floor=0)
            self.assertTrue(d["cycle"])
            cash=3 if name=="温蒂" else 1
            next_state,next_plan=replan_purchase(s,p,d,dict(coins=cash,store=[]),cycled=True)
            self.assertEqual(next_state["roster"],s["roster"])
            self.assertEqual((next_state["coins"],next_state["hires"],next_plan["trades"]),(cash,1,1))

    def test_only_fresh_authorized_trade(self):
        for kw in (dict(maxTrades=0),dict(weights={"温蒂":0}),dict(weights={"温蒂":96}),
                   dict(reserve=1),dict(lockTargets=["温蒂"]),dict(risk="高危")):
            self.assertFalse(self.choice(**kw)[0].get("cycle"))
        self.assertTrue(self.choice(weights={"温蒂":95},cycleTargets=["温蒂"])[0]["cycle"])
        with self.assertRaises(ValueError):
            self.choice(cycleTargets=["仇白"])
        s=dict(yan(),bans=[],coins=3)
        prepare(s,dict(round=10,weights={"风絮":95},batch=True,maxTrades=2))

    @patch("stronghold.live.trade_receipt.time.sleep")
    def test_delay_read_only_and_plus_three(self,_):
        st=dict(round=12,life=17,actualDifficulty=20,coins=6,level=5,roster=[])
        card=dict(name="温蒂",kind="unit",cycle=True,merge=False,cost=3,slot=2)
        post=dict(st,coins=3,remaining=7,coinSlots=[],screen="shop",store="- - 卡达 陨星 余 山".split())
        got=bench({3},opened=True)
        closed=bench({3}),dict(post,screen="shopClosed")
        sold=bench(set()),dict(post,screen="shopClosed",coins=6)
        final=bench(set(),opened=True),dict(post,coins=6)
        detail=bench(())
        detail[335:338,10:275,0]=240
        for price in ("+3","+1"):
            sess=Mock()
            sess.scan.side_effect=[(got,post),closed,closed,sold,sold,final,final]
            sess.reader.capture.side_effect=[closed[0],detail,detail]
            sess.reader.line.side_effect=labels(name="温蒂",price=price)*2
            if price=="+3":
                self.assertEqual(sell_fresh(sess,st,card,3,got,post)["coins"],6)
                self.assertEqual(sess.click.call_count,4)
            else:
                with self.assertRaises(ValueError):
                    sell_fresh(sess,st,card,3,got,post)
                self.assertEqual(sess.click.call_count,2)
