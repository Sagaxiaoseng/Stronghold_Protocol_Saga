"""离线复测单人 16 的 R9，用个人 20 的战力规则。"""
import tempfile
import unittest
from unittest.mock import Mock,patch

from stronghold.live.roll_runner import RollSession,center
from tests.test_market_guards import state,SAFE
from stronghold.strategy.ratings import Ratings,counts,activated
from stronghold.market.roll_policy import prepare,decide,replan_purchase
from stronghold.market.economy import evaluate,sale_check
from stronghold.market.market_guards import vision_guard
from stronghold.market.sale_value import sale_values,group_loss,trade

ORDER=dict(round=9,weights={"空弦":72,"灵知":75,"拉普兰德":100,"华法琳":87},
           rolls=4,floor=2,maxBuys=1,risk="临界")


def r9():
    s=state("镜匠 陨星 拉普兰德 云迹 车尔尼 卡达 耶拉 渡桥 远牙 华法琳 拉普兰德 历阵锐枪芬 空弦* 焰尾 寒檀 灵知",
            round=9,coins=2,free=0,life=21,maxBoard=8,upgradeCost=13,
            layers={"灵巧":69,"远见":30,"奇迹":25,"精准":0},
            bans="萨尔贡 维多利亚 乌萨斯 炎 伊比利亚 精准 迅捷 坚守 奇迹 奥术".split(),
            custom={"阿斯卡纶":5,"维什戴尔":6,"新约能天使":6,"焰狐龙梓兰":5},
            store="一次性促销券 空弦 安洁莉娜 深巡 空弦 -".split())
    for i,xy in {1:[3,2],3:[4,3],4:[3,4],7:[1,3],9:[2,1],10:[2,4],13:[2,3],15:[3,3]}.items():
        s["roster"][i-1]["pos"]=xy
    for u,e in zip(s["roster"],["虹彩活血饮料","莱塔尼亚小鼓","谢拉格不融冰"]):
        u["equipment"]=[e]
    s["active"]=activated(counts(s["roster"]))
    return s


class Sales(unittest.TestCase):
    def test_physical_copies_ordinary_elite_and_field(self):
        s=state("空弦* 空弦 寒檀* 车尔尼",coins=2)
        s["roster"][0].update(pos=[2,3],copies=3,sell=3)
        self.assertEqual(Ratings(s,SAFE).ctx["saleTotal"],1)
        elite=sale_check(s,"圣聆初雪",4,[{"uid":1},4])
        self.assertEqual((elite["refund"],elite["balance"],elite["sellUids"]),(2,0,[1,4]))
        self.assertEqual(sale_check(s,"圣聆初雪",4,["空弦"])["sellUids"],[2])
        self.assertFalse(vision_guard(s,[1])["reject"])
        self.assertTrue(vision_guard(s,[1,2])["reject"])
        self.assertTrue(vision_guard(s,[3])["reject"])
        with self.assertRaises(ValueError):
            sale_check(s,"圣聆初雪",4,[1,1])
        self.assertEqual(len(s["roster"]),4)
        self.assertEqual(s["coins"],2)

    def test_same_character_different_jobs(self):
        s=r9()
        p=prepare(s,ORDER)
        rows=p["saleBook"]["rows"]
        self.assertEqual(len(rows),16)
        self.assertTrue(all(a["refund"]==1 for a in rows))
        self.assertEqual(sum(a["field"] for a in rows),8)
        self.assertTrue(rows[12]["elite"])
        self.assertGreater(rows[2]["use"],rows[10]["use"])
        self.assertGreater(rows[5]["use"],rows[4]["use"])
        d=decide(p,dict(s,screen="shop"),1)
        self.assertEqual((d["op"],d["name"],d["slot"]),("review","空弦",5))
        v=d["salePlan"]
        self.assertEqual([a["uid"] for a in v["sell"]],[5])
        self.assertEqual((v["balance"],v["refund"],v["lost"],v["freezeAfter"]["slot"]),(0,1,[],2))
        self.assertGreater(v["net"],0)
        self.assertEqual(s["coins"],2)
        s["roster"][4]["equipment"]=["莱塔尼亚小鼓"]
        alt=decide(prepare(s,ORDER),dict(s,screen="shop"),1)
        self.assertEqual(alt["salePlan"]["sell"][0]["name"],"卡达")

    def test_multiple_sales_recheck_bonds_and_slots(self):
        s=state("空弦 空弦 寒檀 车尔尼")
        book=sale_values(Ratings(s,SAFE))
        first,second,other,spare=book["rows"]
        self.assertNotIn("远见",group_loss(book,[first])[1])
        self.assertIn("远见",group_loss(book,[first,second])[1])
        item=dict(name="镜匠",cost=3,score=100)
        self.assertIsNone(trade(book,item,0,4))
        suggestion=trade(book,item,1,4,reserve=2)
        self.assertEqual(suggestion["balance"],2)
        self.assertEqual(suggestion["refund"],2)
        self.assertIn(spare,suggestion["sell"])
        self.assertNotIn(other,suggestion["sell"])
        self.assertFalse(trade(book,dict(item,score=35),2,4)["worth"])

    def test_expensive_roster_and_explicit_blocks(self):
        s=r9()
        for u in s["roster"]:
            u["keep"]=True
        obs=dict(s,screen="shop")
        self.assertEqual(decide(prepare(s,ORDER),obs,1)["op"],"freeze")
        for o in (dict(ORDER,autoFreeze=False),dict(ORDER,weights={"空弦":0})):
            self.assertNotIn(decide(prepare(s,o),obs,1)["op"],("freeze","buy"))
        s["round"]=15
        self.assertNotEqual(decide(prepare(s,dict(ORDER,round=15)),dict(s,screen="shop"),1)["op"],"freeze")

    def test_general_advice(self):
        s=r9()
        s["store"].pop()
        plan=evaluate(s,SAFE)
        self.assertEqual(plan["next"]["op"],"check")
        self.assertEqual(plan["salePlan"]["refund"],1)
        self.assertEqual(plan["next"]["freezeAfter"]["slot"],2)
        s["coins"]=3
        d=evaluate(s,SAFE)["next"]
        self.assertEqual((d["op"],d["slot"],d["freezeAfter"]["slot"]),("buy",5,2))

    def test_single_can_be_funded_but_expensive_sale_is_skipped(self):
        s=r9()
        s.update(store=["空弦"],target="空弦")
        s["roster"][15]["keep"]=True
        plan=evaluate(s,SAFE)
        self.assertEqual(plan["salePlan"]["sell"][0]["name"],"车尔尼")
        self.assertNotIn("freezeAfter",plan["next"])
        s["roster"]=[u for u in s["roster"] if u.get("pos")]
        s["active"]=activated(counts(s["roster"]))
        self.assertNotIn("salePlan",evaluate(s,SAFE))

    def test_funded_at_batch_limit_still_reviews_sale_without_click(self):
        s=r9()
        p=prepare(s,ORDER)
        p["lockOnly"]=True
        d=decide(p,dict(s,screen="shop"))
        self.assertEqual((d["op"],d["salePlan"]["sell"][0]["uid"]),("review",5))
        self.assertEqual(d["salePlan"]["freezeAfter"]["slot"],2)

    def test_no_freeze_if_shop_or_receipt_changed(self):
        s=r9()
        s["roster"].pop(4)
        s["coins"]=3
        p=prepare(s,ORDER)
        d=decide(p,dict(s,screen="shop"),1)
        self.assertEqual((d["op"],d["slot"]),("buy",5))
        post=dict(s,screen="shop",coins=0,store=s["store"].copy())
        post["store"][4]="-"
        with self.assertRaises(ValueError):
            replan_purchase(s,p,d,dict(post,coins=1))
        _,after=replan_purchase(s,p,d,post)
        self.assertEqual(decide(after,post,1)["op"],"freeze")
        for i in (1,2):
            obs=dict(post,store=post["store"].copy())
            obs["store"][i]="-"
            self.assertEqual(decide(after,obs,1)["op"],"review")

    @patch("stronghold.live.roll_runner.time.sleep")
    def test_sell_requires_review_then_buy_one_and_freeze_at_zero(self,_):
        with tempfile.TemporaryDirectory() as folder:
            clicks=[]
            run=RollSession(None,lambda f,x,y:clicks.append((x,y)),lambda:True,folder)
            run.reader=Mock()
            run.price=lambda f,d,n:d["cost"]
            run.freeze_state=Mock(side_effect=[False,False,True,True])
            s=r9()
            before=dict(s,screen="shop",remaining=0)
            frames=iter([before,before])
            run.scan=lambda:(None,next(frames))
            result=run.run(before,ORDER)
            self.assertEqual(result["op"],"review")
            self.assertEqual(result["salePlan"]["sell"][0]["name"],"车尔尼")
            self.assertFalse(clicks)
            obs=dict(before,coins=3,roster=[u for u in s["roster"] if u["uid"]!=5])
            post=dict(obs,coins=0,store=obs["store"].copy())
            post["store"][4]="-"
            frames=iter([obs,obs,post,post,post,post,post])
            result=run.run(obs,ORDER)
            self.assertEqual(result["purchases"],["空弦"])
            self.assertEqual(result["lockTarget"],"空弦")
            self.assertTrue(result["frozen"])
            x=center(6,5)
            self.assertEqual(clicks,[(x,610),(x,675),(955,508)])
