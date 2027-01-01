import unittest
from unittest.mock import Mock

from stronghold.market.batch import batch_order
from stronghold.market.roll_policy import prepare, confirmed, replan_purchase, freeze_target
from stronghold.live.roll_runner import center, refine
from tests.test_auto_batch import state, unit, view


def opening(names):
    positions=[[2,2],[1,3],[1,2],[3,2],[2,1],[1,1]]
    return dict(state(),actualDifficulty=20,map="m04",route="炎灵巧",boss="boss_1",
                types=["致命","频次"],custom={"赤刃明霄陈":5},
                bans="卡西米尔 谢拉格 莱塔尼亚 乌萨斯 维多利亚 精准 坚守 远见 聚合 奥术".split(),
                roster=[unit(i+1,n,positions[i]) for i,n in enumerate(names.split())])


class ExpandedShop(unittest.TestCase):
    def test_fund_reserve_applies_once_and_still_protects_four(self):
        s=dict(opening(""),coins=10,upgradeCost=5)
        weights={n:100 for n in ("镜匠","拉普兰德","卡达","陨星")}
        o=batch_order(s,dict(weights=weights,reserve=4,high=80,rolls=0,lastShop=True))
        p=prepare(s,o)
        names=["维式重锤","卡达","陨星","拉普兰德"]
        for slot in (1,2,3):
            obs=view(s,names)
            decision=confirmed(p,obs,obs,0)
            self.assertEqual(decision["op"],"buy")
            names[decision["slot"]-1]="-"
            after=view(s,names,coins=s["coins"]-2)
            s,p=replan_purchase(s,p,decision,after,slot=slot)
        self.assertEqual(s["coins"],4)
        self.assertEqual(p["orders"]["reserve"],4)

    def test_pair_does_not_auto_roll_and_temporary_filler_does_not_freeze(self):
        s=dict(opening("拉普兰德 卡达 陨星"),coins=3,upgradeCost=5)
        o=batch_order(s,dict(weights={"镜匠":100,"卡达":90,"霜叶":85},high=75,floor=2,rolls=2))
        p=prepare(s,o)
        obs=view(s,["随身身份牌","深靛","拜松","卡达"])
        d=confirmed(p,obs,obs,1)
        self.assertEqual((d["op"],d["name"]),("review","卡达"))
        s["coins"]=2
        p=prepare(s,o)
        obs=view(s,["盟约之币","镜匠","霜叶","摆渡人"])
        d=confirmed(p,obs,obs,2)
        self.assertEqual(d["name"],"镜匠")
        post=view(s,["盟约之币","-","霜叶","摆渡人"],coins=0)
        _,p=replan_purchase(s,p,d,post,slot=4)
        self.assertIsNone(freeze_target(p,post,2,ending=True))
        p["orders"]["lockTargets"]=["霜叶"]
        self.assertEqual(freeze_target(p,post,2,ending=True)["name"],"霜叶")

    def test_held_shop_pair_and_legacy_frames(self):
        s=dict(opening("拉普兰德 卡达 陨星 镜匠 陨星 卡达"),round=3,coins=3,level=2,upgradeCost=8)
        o=batch_order(s,dict(weights={"镜匠":100,"拉普兰德":94},high=69,low=59))
        p=prepare(s,o)
        obs=view(s,["-","虹彩活血饮料","霜叶","拉普兰德","镜匠"])
        obs["store"][1]["kind"]="equipment"
        d=confirmed(p,obs,obs,0)
        self.assertEqual((d["op"],d["name"],d["slot"]),("buy","镜匠",5))
        self.assertEqual(center(5,5),center(4,4))
        self.assertIn("对子",p["table"]["镜匠"]["basis"])
        old=dict(obs,store=list(obs["store"]),issues=["商店第 2 格未确认"])
        old["store"][1]=dict(kind="operator",slot=2,raw="虹彩活血饮料",score=.9999,name=None)
        self.assertEqual(confirmed(p,old,old,0),d)
        self.assertIsNone(old["store"][1]["name"])
        old["store"][1]["score"]=.5
        self.assertEqual(confirmed(p,old,old,0)["op"],"review")
        # 升二后的普通商店首格售空，第二格仍是干员。
        actual=view(s,["-","霜叶","霜叶","拉普兰德","镜匠"])
        self.assertEqual(confirmed(p,actual,actual,0)["op"],"buy")
        for invalid in (["盟约之币","虹彩活血饮料","霜叶","拉普兰德","镜匠"],
                        ["-","虹彩活血饮料","诗怀雅","拉普兰德","镜匠"]):
            bad=view(s,invalid)
            self.assertEqual(confirmed(p,bad,bad,0)["op"],"review")

    def test_level_four_slot_order_and_reread(self):
        import numpy as np
        s=dict(opening("卡达 陨星"),round=7,coins=6,level=4,upgradeCost=10)
        p=prepare(s,batch_order(s,dict(weights={"诗怀雅":94})))
        obs=view(s,["-","精准狙击镜","青枳","罗比菈塔","海沫","诗怀雅"])
        obs["store"][1].update(name=None,raw="精准狙击境",score=.57)
        obs["issues"]=["商店第 2 格未确认"]
        reader=Mock()
        reader.line.return_value=("精准狙击镜",.95)
        refine(reader,np.zeros((720,1152,3),dtype=np.uint8),obs)
        self.assertEqual(obs["issues"],[])
        self.assertEqual(obs["store"][1]["kind"],"equipment")
        self.assertNotIn("第2槽",confirmed(p,obs,obs,0).get("why",""))
        self.assertEqual(center(6,2),center(5,1))
