"""回放 R10 高危时的临时投资人招募，不把补第二名算成点亮三人。"""
import unittest

from stronghold.market.recruit_gear import PHONE
from stronghold.market.roll_policy import decide, prepare
from tests.test_auto_batch import unit
from tests.test_expanded_shop import opening


def replay(coins=2,*,weights=None,other=None,life=12,inventory=None,**orders):
    s=opening("")
    s["bans"].remove("聚合")
    roster=[unit(1,"陨星",slot=8,elite=True),unit(2,"塞雷娅",[1,2]),
            unit(3,"Mon3tr",[2,2]),unit(4,"锡人",slot=10),unit(5,"风絮",[1,3]),
            unit(6,"夕",[2,1]),unit(7,"仇白",[3,3]),unit(8,"余",[4,2]),
            unit(9,"华法琳",[2,3],elite=True),unit(10,"赤刃明霄陈",[3,2]),
            unit(11,"风絮",slot=9),unit(12,"诗怀雅",slot=7)]
    s.update(round=10,coins=coins,life=life,hires=8,level=5,roster=roster,upgradeCost=12,inventory=inventory or [],
             layers={"灵巧":79,"炎":48,"聚合":19,"投资人":4})
    w={PHONE:90,"锡人":0,"山":95,"老鲤":97,"可露希尔":94,"风絮":100,"诗怀雅":0}
    w.update(weights or {})
    o=dict(round=10,rolls=3,floor=0,high=76,low=71,weights=w,lockTargets=["风絮"],**orders)
    p=prepare(s,o)
    d=decide(p,dict(s,screen="shop",store=[PHONE]+(other or ["-"]*5)))
    return p["table"][PHONE],d


class InvestorPhone(unittest.TestCase):
    def test_held_tin_but_no_new_copy(self):
        phone,d=replay()
        self.assertEqual((d["op"],d["name"]),("review",PHONE))
        info=d["recruit"]
        self.assertEqual((info["uid"],info["carrier"],info["chance"],info["need"]),(4,"锡人",1,2))
        self.assertEqual(set(info["seekAny"]),{"可露希尔","山","老鲤"})
        self.assertGreaterEqual(phone["score"],76)
        _,owned=replay(inventory=[PHONE])
        self.assertTrue(owned["recruit"]["owned"])
        self.assertEqual(owned["recruit"]["total"],0)

    def test_short_cash_and_same_shop_triple(self):
        _,short=replay(1)
        self.assertEqual(short["op"],"review")
        self.assertIn("冻结",short["why"])
        _,d=replay(other=["温蒂","斥罪","卡涅利安","铸铁","风絮"])
        self.assertEqual((d["op"],d["name"]),("review","风絮"))
        self.assertIn("卖诗怀雅",d["why"])
        self.assertIn("给锡人",d["why"])

    def test_do_not_promote_forbidden_or_ineligible(self):
        for args in ({"weights":{PHONE:0}},{"weights":{"山":0}},{"weights":{"老鲤":0}},
                     {"recruitTargets":["风絮"]},{"life":2}):
            with self.subTest(args=args):
                phone,d=replay(**args)
                self.assertFalse((phone["recruit"] or {}).get("directInvestor"))
                self.assertNotEqual(d.get("name"),PHONE)
