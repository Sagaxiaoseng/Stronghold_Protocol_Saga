import unittest
from stronghold.market.roll_policy import prepare,decide,confirmed,after_buy
from stronghold.live.roll_runner import RollSession,center
from unittest.mock import patch
import tempfile


class TestPolicy(unittest.TestCase):
    def setUp(self):
        self.s=dict(bans=[],custom={},protocol="小贾斯汀",map="m03",mode="个人20",actualDifficulty=16,types=[],
                    route="自动",layers={},roster=[],life=23,hires=0,round=1,level=1,coins=4)
        self.order=dict(round=1,weights={"镜匠":100,"拉普兰德":100,"见钱眼开玩偶":97,"角峰":75,
                        "拟态物质":99,"野鬃":5,"灰喉":5,"随身身份牌":0},rolls=4)
        self.p=prepare(self.s,self.order)
        self.o=dict(self.s,screen="shop",actualDifficulty=16,remaining=8,
                    store=["随身身份牌","野鬃","灰喉","灰喉"])

    def test_n17_requires_matching_plan_and_observation(self):
        plan=prepare(dict(self.s,actualDifficulty=17),self.order)
        obs=dict(self.o,actualDifficulty=17)
        self.assertEqual((plan["mode"],decide(plan,obs)["op"]),("个人20","roll"))
        self.assertEqual(decide(plan,self.o)["op"],"review")
        self.assertEqual(decide(self.p,obs)["op"],"review")

    def test_three_tiers(self):
        self.assertEqual(decide(self.p,self.o)["op"],"roll")
        self.o["store"][2]="角峰"
        self.assertEqual(decide(self.p,self.o)["op"],"review")
        self.o["store"][3]="镜匠"
        self.assertEqual(decide(self.p,self.o)["slot"],4)
        self.assertEqual(decide(self.p,self.o)["op"],"buy")

    def test_gear(self):
        self.o["store"][0]="见钱眼开玩偶"
        self.assertEqual(decide(self.p,self.o)["op"],"roll")
        self.assertTrue(self.p["table"]["见钱眼开玩偶"]["reason"])
        self.o["store"][3]="拉普兰德"
        self.assertEqual(decide(self.p,self.o)["slot"],4)
        self.o["store"][3]="-"
        self.o["store"][0]="拟态物质"
        self.assertEqual(decide(self.p,self.o)["op"],"roll")

    def test_budget(self):
        self.assertEqual(decide(self.p,self.o,4)["op"],"stop")
        self.p["orders"]["reserve"]=3
        self.assertEqual(decide(self.p,self.o)["op"],"stop")
        self.o["store"][2]="镜匠"
        self.assertEqual(decide(self.p,self.o)["op"],"review")
        self.p["orders"]["reserve"]=0
        self.p["bench"]=10
        self.assertEqual(decide(self.p,self.o)["op"],"review")

    def test_unknown(self):
        for k,v in dict(actualDifficulty=20,level=3,round=2,screen="battle",
                        coins=5,life=9,store=[],remaining=4).items():
            self.assertEqual(confirmed(self.p,self.o,dict(self.o,**{k:v}),0)["op"],"review")
        self.o["store"][1]="?"
        self.assertEqual(decide(self.p,self.o)["op"],"review")

    def test_invalid(self):
        for d in (dict(round=3),dict(weights={"错误":70}),dict(weights={"镜匠":110}),
                  dict(rolls=-1),dict(reserve=8),dict(high=50)):
            with self.assertRaises(ValueError):
                prepare(self.s,dict(self.order,**d))

    @patch("stronghold.live.roll_runner.time.sleep")
    def test_one_batch(self,_):
        with tempfile.TemporaryDirectory() as folder:
            actions=[]
            session=RollSession(None,lambda frame,x,y:actions.append((x,y)),lambda:True,folder)
            b=dict(self.o,coins=3,store=["随身身份牌","镜匠","灰喉","野鬃"])
            after=dict(b,coins=1,store=["随身身份牌","-","灰喉","野鬃"])
            stream=iter([self.o,self.o,b,b,after])
            session.reader=unittest.mock.Mock()
            session.scan=lambda:(None,next(stream))
            session.price=lambda f,d,n:d["cost"]
            result=session.run(self.s,self.order)
            self.assertTrue(result["verified"])
            self.assertEqual(actions,[(1096,508),(center(4,2),610),(center(4,2),675)])

    def test_wrong_price(self):
        with tempfile.TemporaryDirectory() as folder:
            session=RollSession(None,self.fail,lambda:True,folder)
            session.scan=lambda:(None,self.o)
            session.price=lambda *args:0
            self.assertEqual(session.run(self.s,self.order)["op"],"review")

    @patch("stronghold.live.roll_runner.time.sleep")
    def test_buy_twice_and_recompute(self,_):
        with tempfile.TemporaryDirectory() as folder:
            actions=[]
            session=RollSession(None,lambda frame,x,y:actions.append((x,y)),lambda:True,folder)
            a=dict(self.o,store=["随身身份牌","镜匠","灰喉","拉普兰德"])
            b=dict(a,coins=2,store=["随身身份牌","-","灰喉","拉普兰德"])
            after=dict(b,coins=0,store=["随身身份牌","-","灰喉","-"])
            stream=iter([a,a,b,b,b,after])
            session.reader=unittest.mock.Mock()
            session.scan=lambda:(None,next(stream))
            session.price=lambda f,d,n:d["cost"]
            result=session.run(self.s,dict(self.order,maxBuys=2))
            self.assertTrue(result["verified"])
            self.assertEqual(set(result["purchases"]),{"镜匠","拉普兰德"})
            self.assertEqual(len(actions),4)

    def test_free_and_n20(self):
        self.assertEqual(self.p["mode"],"个人20")
        self.assertGreater(self.p["combat"]["cases"],0)
        self.p["orders"]["floor"]=4
        self.p["free"]=1
        self.assertEqual(decide(self.p,self.o),dict(op="roll",cost=0))
        self.p["free"]=0
        self.assertEqual(decide(self.p,self.o)["op"],"stop")

    def test_reward_screen(self):
        p=prepare(self.s,dict(self.order,weights={"雪猎":99,"复奏":95,"云迹":97}))
        o=dict(self.o,store=["-","雪猎","复奏","云迹"])
        self.assertEqual(decide(p,o)["op"],"review")
        self.assertIn("三选一",decide(p,o)["why"])

    def test_both_frames_stale(self):
        stale=dict(self.o,remaining=7)
        self.assertEqual(confirmed(self.p,stale,stale,0)["op"],"review")

    def test_alternatives(self):
        order=dict(self.order,alternatives=[["拉普兰德","镜匠"]])
        updated=after_buy(order,"拉普兰德")
        self.assertEqual(updated["weights"]["镜匠"],0)
        self.assertEqual(updated["weights"]["角峰"],75)
        self.assertEqual(order["weights"]["镜匠"],100)
        with self.assertRaises(ValueError):
            prepare(self.s,dict(order,alternatives=[["镜匠","雾"]]))

    @patch("stronghold.live.roll_runner.time.sleep")
    def test_animation_and_late_receipt(self,_):
        with tempfile.TemporaryDirectory() as folder:
            clicks=[]
            session=RollSession(None,lambda f,x,y:clicks.append((x,y)),lambda:True,folder)
            fresh=dict(self.o,coins=3,store=["随身身份牌","镜匠","灰喉","野鬃"])
            animation=dict(fresh,store=["-","?","?","-"])
            late=dict(fresh,store=["随身身份牌","-","灰喉","野鬃"])
            paid=dict(late,coins=1)
            stream=iter([self.o,self.o,animation,fresh,fresh,fresh,late,paid])
            session.reader=unittest.mock.Mock()
            session.scan=lambda:(None,next(stream))
            session.price=lambda f,d,n:d["cost"]
            result=session.run(self.s,self.order)
            self.assertTrue(result["verified"])
            self.assertEqual(result["refresh"],1)
            self.assertEqual(len(clicks),3)

    @patch("stronghold.live.roll_runner.time.sleep")
    def test_no_double_charge(self,_):
        with tempfile.TemporaryDirectory() as folder:
            clicks=[]
            session=RollSession(None,lambda f,x,y:clicks.append((x,y)),lambda:True,folder)
            offer=dict(self.o,store=["随身身份牌","镜匠","灰喉","野鬃"])
            late=dict(offer,store=["随身身份牌","-","灰喉","野鬃"])
            stream=iter([offer,offer,late,late])
            session.reader=unittest.mock.Mock()
            session.scan=lambda:(None,next(stream))
            session.price=lambda f,d,n:d["cost"]
            result=session.run(self.s,self.order)
            self.assertFalse(result["verified"])
            self.assertEqual(result["op"],"review")
            self.assertEqual(len(clicks),2)
