"""离线复核盟约之币与现金，禁止用未兑换面额自动买卖。"""
import unittest
from stronghold.market.coin_budget import TOKEN, amounts, budget
from stronghold.market.roll_policy import prepare, confirmed, decide
from stronghold.paths import LOCAL, MAA_MODELS, MAA_PACKAGES


class CoinBudget(unittest.TestCase):
    def test_inventory_and_receipt(self):
        old = dict(inventory=[TOKEN, "见钱眼开玩偶", TOKEN+"★"])
        self.assertEqual(amounts(old), [None, 2])
        self.assertEqual(amounts(dict(inventory=[dict(name=TOKEN, elite=True),
                                                dict(name=TOKEN, upgraded=True),
                                                dict(name=TOKEN, value=1)])), [2,2,1])
        self.assertEqual(amounts(dict(old, coinSlots=[dict(slot=4,value=2)])), [2])
        self.assertEqual(amounts(dict(old, coinSlots=[])), [])
        with self.assertRaises(ValueError):
            amounts(dict(coinSlots=[dict(slot=4,value=2)]*2))
        funds = budget(7, amounts(old), 5)
        self.assertEqual((funds["cash"], funds["redeemable"], funds["afterRedeem"],
                          funds["spendableAfter"], funds["unconfirmed"]), (7,2,9,4,1))

    def test_no_virtual_cash_or_double_count(self):
        s=dict(bans=[],custom={},protocol="小贾斯汀",map="m03",mode="个人20",actualDifficulty=20,
               types=[],route="自动",layers={},roster=[],life=23,hires=0,round=1,level=1,coins=1,
               inventory=[TOKEN+"★"])
        order=dict(round=1,weights={"镜匠":100},rolls=1)
        p=prepare(s,order)
        o=dict(s,screen="shop",remaining=8,store=["-","镜匠","-","-"],
               coinSlots=[dict(slot=5,value=2)])
        result=confirmed(p,o,o,0)
        self.assertEqual((result["op"],result["possibleBundle"]),("review",["镜匠"]))
        self.assertEqual((p["coins"],result["coinBudget"]["afterRedeem"]),(1,3))
        unclear=dict(o,coinSlots=[dict(slot=5,value=None)])
        self.assertEqual(confirmed(p,o,unclear,0)["why"],"两帧不一致")
        self.assertEqual(confirmed(p,unclear,unclear,0)["coinBudget"]["redeemable"],0)
        checked=dict(o,coins=3,coinSlots=[])
        self.assertEqual(decide(p,checked)["op"],"review")
        fresh=prepare(dict(s,coins=3,coinSlots=[]),order)
        self.assertEqual(confirmed(fresh,checked,checked,0)["op"],"buy")

    def test_same_shop_investor(self):
        s=dict(mode="个人20",actualDifficulty=20,round=11,level=5,coins=7,life=14,
               types=[],protocol="小贾斯汀",route="炎灵巧",map="m12",layers={"炎":98},
               roster=[dict(name="锡人",uid=1,pos=None)],bans=[],custom={},hires=3)
        p=prepare(s,dict(round=11,weights={"仇白":95},rolls=1))
        obs=dict(s,screen="shop",remaining=8,coinSlots=[dict(slot=4,value=2)],
                 store=["博士投影","-","-","-","-","山"])
        result=confirmed(p,obs,obs,0)
        self.assertEqual(result["op"],"review")
        self.assertEqual(result["possibleBundle"],["博士投影","山"])
        self.assertEqual(result["coinBudget"]["afterRedeem"],9)
        p["orders"]["reserve"]=2
        self.assertNotIn("possibleBundle",decide(p,obs))


ARCHIVE=LOCAL/"实战接管"/"20261227_225529_67jhmfdu"/"记录"


@unittest.skipUnless(ARCHIVE.is_dir() and MAA_PACKAGES.is_dir() and MAA_MODELS.is_dir(),
                     "未安装本机 N20 记录或 Maa OCR 资源")
class CoinReplay(unittest.TestCase):
    def test_shop_detail_receipt(self):
        from stronghold.live._cv import cv2
        from stronghold.live.live_vision import Vision
        from stronghold.live.maa_reader import MaaReader
        import numpy as np

        with MaaReader(live=False) as reader:
            vis=Vision(reader)
            def scan(stamp):
                p=next(ARCHIVE.glob(stamp+"_*.jpg"))
                return vis.scan(cv2.imdecode(np.fromfile(str(p),dtype=np.uint8),1),shop_only=True)
            self.assertEqual(amounts(scan("230543")),[1])
            self.assertEqual(scan("230615")["coinValue"],1)
            obs=scan("232613")
            self.assertEqual((obs["coins"],obs["coinSlots"]),(7,[dict(slot=4,value=2)]))
            before,after=scan("232834"),scan("232846")
            self.assertEqual((before["coins"],before["coinValue"],after["coins"]),(15,2,17))
            self.assertEqual(after["screen"],"shopClosed")
            self.assertEqual(scan("232905")["coinSlots"],[])
