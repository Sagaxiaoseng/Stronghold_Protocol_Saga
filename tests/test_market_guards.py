"""小贾斯汀单人 16 按 20 复盘，所有测试均离线。"""
import unittest

from stronghold.market.economy import evaluate, sale_check
from stronghold.live.local_turn import score, small
from stronghold.market.market_guards import vision_guard
from stronghold.strategy.ratings import Ratings, activated, counts
from stronghold.market.roll_policy import prepare, decide
from tests.test_economy import game, SAFE
from tests.test_miracle import guide


def state(names="空弦* 空弦 寒檀 华法琳 华法琳", **changes):
    s=game(names,life=14,round=11,level=5,coins=15,upgradeCost=11,free=1,
           brief=True,protocol="小贾斯汀",map="m09",bans=[],custom={},actualDifficulty=16,
           layers={"远见":82,"奇迹":33})
    s["active"]=activated(counts(s["roster"]))
    return dict(s,**changes)


class MarketGuards(unittest.TestCase):
    def test_vision_elite_and_plain_count_once(self):
        s=state()
        s["roster"][0]["pos"]=[2,3]
        self.assertEqual(vision_guard(s)["keep"],["寒檀","空弦"])
        self.assertFalse(vision_guard(s,["空弦"])["reject"])
        self.assertTrue(sale_check(s,"圣聆初雪",4,["寒檀"])["reject"])
        self.assertTrue(sale_check(s,"渡桥",2,["寒檀"])["reject"])
        self.assertFalse(vision_guard(state("空弦* 空弦",active={}))["active"])

    def test_check_whole_sale_before_buy_even_if_not_a_pair(self):
        s=state("空弦* 空弦 寒檀 耶拉 云迹",sellPlan={"sell":["耶拉","寒檀","云迹"]})
        s,out=score(s,SAFE)
        self.assertEqual(out["next"]["op"],"check")
        self.assertIn("寒檀",small(s,out)["vision"])
        self.assertTrue({"寒檀","空弦"}<=set(out["protect"]))
        self.assertEqual(guide(roster=s["roster"],sellPlan=s["sellPlan"])["next"]["op"],"check")
        p=prepare(s,dict(round=11,weights={"空弦":100}))
        self.assertEqual(decide(p,{})["op"],"review")

    def test_recheck_after_substitute_and_batch_sale(self):
        s=state("空弦* 寒檀 纯烬艾雅法拉")
        self.assertFalse(vision_guard(s,["寒檀"])["reject"])
        self.assertTrue(vision_guard(s,["寒檀","纯烬艾雅法拉"])["reject"])
        s=state("空弦 寒檀 寒檀")
        self.assertFalse(vision_guard(s,["寒檀"])["reject"])
        self.assertTrue(vision_guard(s,["寒檀","寒檀"])["reject"])
        self.assertTrue(vision_guard(state("空弦 耶拉",active={"远见":2}),["耶拉"])["reject"])

    def test_recover_without_adding_unlisted_auto_buys(self):
        shop="雪祀之衣 空弦 寒檀 车尔尼 星源 渡桥".split()
        s=state("空弦* 空弦",level=6,store=shop)
        self.assertIn(evaluate(s,SAFE)["next"]["name"],["寒檀","渡桥"])
        p=prepare(s,dict(round=11,weights={"空弦":10},rolls=2))
        d=decide(p,dict(s,screen="shop"))
        self.assertEqual(d["op"],"review")
        self.assertIn("远见",d["why"])

    def test_six_is_a_score_cost_not_a_change_in_odds(self):
        for m,active,penalty in [(99,True,12),(100,True,3),(100,False,12)]:
            s=state("空弦 寒檀",layers={"奇迹":m},active={"奇迹":2} if active else {})
            e=evaluate(s,SAFE)
            self.assertEqual(e["routes"][1]["sixPenalty"],penalty)
            cmp=e["comparison"][1]
            self.assertAlmostEqual(cmp["beforeLevel"]-cmp["net"],penalty)
            self.assertEqual(cmp["wallet"],4)
        s=state()
        e=evaluate(s,SAFE)
        self.assertGreater(e["routes"][1]["sixPenalty"],12)
        self.assertNotEqual(e["next"]["op"],"upgrade")
        self.assertNotIn("sixPenalty",evaluate(dict(s,upgradeCost=0),SAFE)["routes"][1])
        self.assertNotIn("sixPenalty",evaluate(dict(s,level=6),SAFE)["routes"][0])

    def test_miracle_schedule_cannot_force_poor_upgrade(self):
        base=dict(round=14,level=5,coins=13,upgradeCost=9,store=[])
        for m,expect in [(99,False),(100,True)]:
            self.assertEqual(guide(**base,layers={"奇迹":m})["next"]["op"]=="upgrade",expect)

    def test_cap_requires_proximity_and_enough_casts(self):
        s=state("华法琳* 空弦* 纯烬艾雅法拉 迷迭香 Mon3tr",waveSeconds=100)
        w,a,_,r,m=s["roster"]
        w.update(pos=[2,4],facing="下")
        a.update(pos=[2,3],facing="右")
        r.update(pos=[3,3],facing="右")
        for pos,elite,seconds,gain in [([1,3],False,100,19),([5,2],False,100,14),
                                       ([1,3],True,100,23),([1,3],True,8,4)]:
            m.update(pos=pos,elite=elite)
            q=Ratings(dict(s,active=activated(counts(s["roster"])),waveSeconds=seconds),SAFE)
            self.assertEqual(q.hold[id(w)]["layers"]["gain"],{"精准":gain,"远见":gain})
            extra=q.hold[id(m)]["layers"]["capExtra"]
            self.assertEqual(extra.get("远见",0),max(0,gain-14))

    def test_mon3tr_requires_recipient_only(self):
        from stronghold.strategy.operator_traits import cap_percent, cap_gain
        for dx in range(-2,3):
            for dy in range(-2,3):
                pct=cap_percent([4+dx,2+dy],[{"name":"Mon3tr","pos":[4,2]}])
                self.assertEqual(pct,30 if max(abs(dx),abs(dy))==1 else 0)
        self.assertEqual([cap_gain(k,100,30) for k in (6,7,9,14)],[8,10,12,19])
        s=state("华法琳* 空弦* 纯烬艾雅法拉 迷迭香 Mon3tr",waveSeconds=100)
        w,a,_,r,m=s["roster"]
        w.update(pos=[2,4],facing="下")
        r.update(pos=[3,3],facing="右")
        # 第一组仅覆盖空弦，第二组仅覆盖华法琳。
        for pos,goal in [([1,2],19),([1,4],14)]:
            m.update(pos=pos)
            if goal==14:
                w.update(pos=[2,3],facing="下")
            a.update(pos=[2,w["pos"][1]-1],facing="右")
            q=Ratings(dict(s,active=activated(counts(s["roster"]))),SAFE)
            self.assertEqual(q.hold[id(w)]["layers"]["gain"]["远见"],goal)
            self.assertEqual(q.hold[id(m)]["layers"]["capExtra"].get("远见",0),goal-14)
            # 单独测新卡评分，不能先把目标的开技次数截到 7。
            trial=dict(s,roster=[w,r,m],active={"精准":3,"远见":2},map=None)
            hint=Ratings(trial,SAFE).next_copy("空弦")["supportPlan"]
            self.assertEqual(hint["conditional"]["远见"],goal)

    def test_buff_caps_use_eligible_target_and_facing(self):
        from stronghold.strategy.miracle import cloud_timing
        s=state("云迹 Mon3tr",active={"奇迹":2},round=12)
        s["roster"][0].update(pos=[2,2])
        s["roster"][1].update(pos=[1,1])
        self.assertEqual(cloud_timing(s,True)[0]["baseLayers"],8)
        s["roster"][1].update(pos=[4,2])
        self.assertEqual(cloud_timing(s,True)[0]["baseLayers"],6)
        s=state("薇薇安娜 霍尔海雅 陨星 凛御银灰",waveSeconds=100,
                active={"奥术":2,"灵巧":2,"精准":3})
        v,h,m,g=s["roster"]
        for u,pos in zip(s["roster"],[[1,1],[3,4],[4,2],[4,1]]):
            u.update(pos=pos,facing="上")
        q=Ratings(s,SAFE)
        self.assertEqual(q.hold[id(h)]["layers"]["gain"]["奥术"],15)
        self.assertEqual(q.hold[id(v)]["layers"]["capExtra"]["奥术"],7)
        self.assertEqual(q.hold[id(m)]["layers"]["gain"]["灵巧"],4)
        self.assertEqual(q.hold[id(g)]["layers"]["capExtra"],{"灵巧":2})
        g.update(facing="右")
        q=Ratings(s,SAFE)
        self.assertEqual(q.hold[id(m)]["layers"]["gain"]["灵巧"],2)
        self.assertEqual(q.hold[id(g)]["layers"]["capExtra"],{})

    def test_investment_precedes_the_merge(self):
        shop="雪祀之衣 华法琳 凛御银灰 车尔尼 星源 渡桥".split()
        s=state("锡人 山 华法琳 华法琳",store=shop,layers={},coins=7)
        result=evaluate(s,SAFE)
        f=result["fivePlan"]
        self.assertEqual(f["sequence"],["凛御银灰","华法琳"])
        self.assertEqual(result["next"]["name"],"凛御银灰")
        self.assertNotIn("薇薇安娜",f["seek"])
        self.assertIn("薇薇安娜",f["support"])
        self.assertEqual(f["investors"]["orbs"],1)
        self.assertAlmostEqual(f["viaPair"],result["routes"][0]["complete"]*f["ifMerged"],places=5)
        for patch in [dict(coins=6),dict(banned=["缪尔赛思"]),dict(upgradeReserve=1),
                      dict(transferTargets={}),dict(remainingSeconds=3)]:
            self.assertEqual(evaluate(dict(s,**patch),SAFE)["next"]["name"],"华法琳")
        for w,op,name in [(None,"review","凛御银灰"),(100,"buy","凛御银灰"),(0,"buy","华法琳")]:
            weights={"华法琳":100}
            if w is not None:
                weights["凛御银灰"]=w
            p=prepare(s,dict(round=11,weights=weights,risk="宽裕"))
            action=decide(p,dict(s,screen="shop"))
            self.assertEqual((action["op"],action["name"]),(op,name))

    def test_investor_and_mue_count_distinct_names_before_reward(self):
        for names,layers,expected in [("锡人 山 山*",100,1),("锡人 山 薇薇安娜",100,1),
                                      ("锡人 山 凛御银灰",0,2),("锡人 山 凛御银灰",99,2),
                                      ("锡人 山 凛御银灰",100,3)]:
            s=state(names,layers={"投资人":layers},eliteChoices=["锏","缪尔赛思","逻各斯"])
            e=evaluate(s,SAFE)
            orb=next(a for a in e["eliteChoices"] if a["name"]=="缪尔赛思")["transfer"]
            self.assertEqual(orb["orbs"],expected)
            self.assertNotIn("target",orb)
            if expected>1:
                self.assertEqual(e["next"]["orbs"],expected)
                self.assertEqual(e["next"]["cost"],0)
                self.assertEqual(e["next"]["name"],"缪尔赛思")

    def test_orb_is_reviewed_not_blindly_bought(self):
        s=state("华法琳 Mon3tr",round=14,level=6)
        for i,u in enumerate(s["roster"]):
            u["pos"]=[i+1,3]
        obs=dict(s,screen="shop",store="歌利亚头盔 艾雅法拉 安洁莉娜 星源 缪尔赛思 安洁莉娜".split())
        p=prepare(s,dict(round=14,weights={"缪尔赛思":46},rolls=3))
        self.assertEqual(decide(p,obs)["op"],"review")
        self.assertIn("聚合",decide(p,obs)["why"])
        p=prepare(s,dict(round=14,weights={"缪尔赛思":0},rolls=3))
        self.assertIsNone(p["orbReview"])
