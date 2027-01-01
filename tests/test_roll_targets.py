"""买入时重评同一店，离线复用 Maa 的双帧与回执流程。"""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock,patch

from stronghold.market.roll_policy import decide,prepare,replan_purchase
from stronghold.live.roll_runner import RollSession,center
from tests.test_market_guards import state


def snapshot(roster="凛御银灰",**changes):
    return dict(state(roster,layers={},store="雪祀之衣 圣聆初雪 灵知 角峰 星源 渡桥".split()),
                **changes)


def orders(**changes):
    return dict(dict(round=11,weights={"圣聆初雪":100,"灵知":45},maxBuys=3,rolls=2,risk="宽裕"),**changes)


def observe(s,**changes):
    return dict(dict(s,screen="shop",remaining=8),**changes)


class AdaptiveOrders(unittest.TestCase):
    def test_whole_shop_from_zero_and_no_permanent_boost(self):
        s=snapshot("",store="雪祀之衣 凛御银灰 圣聆初雪 灵知 角峰 渡桥".split())
        p=prepare(s,orders(weights={"凛御银灰":100,"圣聆初雪":100,"灵知":45}))
        taken=[]
        for i in range(3):
            d=decide(p,observe(s))
            self.assertEqual(d["op"],"buy")
            taken.append(d["name"])
            post=observe(s,coins=s["coins"]-d["cost"],store=s["store"].copy())
            post["store"][d["slot"]-1]="-"
            s,p=replan_purchase(s,p,d,post)
            self.assertEqual("谢拉格" in p["gaps"],i==1)
        self.assertEqual(set(taken[:2]),{"凛御银灰","圣聆初雪"})
        self.assertEqual(taken[-1],"角峰")
        self.assertEqual(s["coins"],5)
        self.assertEqual(decide(p,observe(s))["op"],"roll")

    def test_score_changes_use_current_state_once(self):
        from stronghold.market.roll_targets import reweight, unit_score
        def entry(dynamic):
            return dict(model=70,kind="unit",firstPart=False,dynamic=dynamic,score=unit_score(70,dynamic),reason="")
        first={"table":{"甲":entry(50)}}
        second={"甲":entry(70)}
        reweight(first,second)
        self.assertEqual(second["甲"]["score"],70)
        third={"甲":entry(70)}
        reweight({"table":second},third)
        self.assertEqual(third,second)
        final={"甲":entry(34)}
        reweight({"table":third},final)
        self.assertEqual(final["甲"]["score"],46.6)

    def test_gap_reopens_same_shop_and_closes_after_one(self):
        s=snapshot()
        p=prepare(s,orders())
        a=decide(p,observe(s))
        self.assertEqual(a["name"],"圣聆初雪")
        self.assertLess(p["table"]["灵知"]["score"],60)
        b=observe(s,coins=11,store="雪祀之衣 - 灵知 角峰 星源 渡桥".split())
        s,p=replan_purchase(s,p,a,b)
        self.assertGreaterEqual(p["table"]["灵知"]["score"],80)
        self.assertGreaterEqual(p["table"]["角峰"]["score"],80)
        take=decide(p,b)
        self.assertEqual((take["op"],take["name"]),("buy","角峰"))
        c=observe(s,coins=9,store="雪祀之衣 - 灵知 - 星源 渡桥".split())
        s,p=replan_purchase(s,p,take,c)
        self.assertLess(p["table"]["灵知"]["score"],60)
        self.assertEqual(decide(p,c)["op"],"roll")
        self.assertNotIn("谢拉格",s["active"])
        self.assertEqual(len(p["pending"]["谢拉格"]),3)
        self.assertNotIn("谢拉格",p["gaps"])
        self.assertEqual(p["orders"]["weights"]["灵知"],45)

    def test_explicit_veto_no_rerank_and_duplicates(self):
        s=snapshot("凛御银灰 圣聆初雪",store="雪祀之衣 - 灵知 角峰 星源 渡桥".split())
        p=prepare(s,orders(weights={"灵知":0,"角峰":0}))
        self.assertEqual(decide(p,observe(s))["op"],"roll")
        self.assertEqual(p["table"]["灵知"]["score"],0)
        self.assertNotIn("角峰",p["gaps"]["谢拉格"]["candidates"])
        # 禁止扩展名单且已有圣聆初雪，下一张低于门槛，不能靠名单外商品抬高刷新收益。
        blocked=decide(prepare(s,orders(dynamicTargets=False)),observe(s))
        self.assertEqual(blocked["op"],"stop")
        self.assertLess(blocked["economyCheck"]["roll"]["value"],0)
        few=snapshot("凛御银灰 凛御银灰*")
        self.assertFalse(prepare(few,orders())["gaps"])
        self.assertNotIn("谢拉格",prepare(snapshot("凛御银灰 圣聆初雪 耶拉"),orders())["gaps"])
        with self.assertRaises(ValueError):
            prepare(s,orders(dynamicTargets="否"))

    def test_risk_or_no_room_returns_review_and_reserve_is_respected(self):
        s=snapshot("凛御银灰 圣聆初雪",store="雪祀之衣 - 灵知 - 星源 渡桥".split())
        for case,order in [(dict(s,maxBoard=2),orders()),(s,orders(risk="高危")),
                           (dict(s,round=14),orders(round=14)),(s,orders(reserve=13))]:
            action=decide(prepare(case,order),observe(case))
            self.assertEqual(action["op"],"review")
        s["store"][3]="角峰"
        self.assertEqual(decide(prepare(s,orders(reserve=13)),observe(s))["name"],"角峰")

    def test_only_live_distinct_names_trigger(self):
        s=snapshot("凛御银灰 圣聆初雪",banned=["灵知"])
        p=prepare(s,orders())
        self.assertNotIn("灵知",p["gaps"]["谢拉格"]["candidates"])
        self.assertNotIn("凛御银灰",p["gaps"]["谢拉格"]["candidates"])
        s=snapshot("凛御银灰 圣聆初雪 角峰")
        for i,u in enumerate(s["roster"]):
            u["pos"]=[i+1,4]
        p=prepare(s,orders())
        self.assertNotIn("谢拉格",p["gaps"])
        self.assertNotIn("谢拉格",p["pending"])

    @patch("stronghold.live.roll_runner.time.sleep")
    def test_maa_batch_rechecks_before_any_refresh(self,_):
        with tempfile.TemporaryDirectory() as folder:
            clicks=[]
            a=observe(snapshot())
            b=observe(a,coins=11,store="雪祀之衣 - 灵知 角峰 星源 渡桥".split())
            c=observe(b,coins=9,store="雪祀之衣 - 灵知 - 星源 渡桥".split())
            session=RollSession(None,lambda _,x,y:clicks.append((x,y)),lambda:True,folder)
            stream=iter([a,a,b,b,b,c])
            session.reader=Mock()
            session.scan=lambda:(None,next(stream))
            session.price=lambda f,d,n:d["cost"]
            result=session.run(a,orders(maxBuys=2))
            self.assertEqual(result["purchases"],["圣聆初雪","角峰"])
            self.assertEqual(result["refresh"],0)
            self.assertEqual(clicks,[(center(6,i),y) for i in (2,4) for y in (610,675)])
            events=[json.loads(line) for line in (Path(folder)/"rolls.jsonl").read_text(encoding="utf8").splitlines()]
            updates=[a for a in events if "rerankMs" in a]
            self.assertEqual(len(updates),2)
            self.assertIn("谢拉格",updates[0]["updated"]["gaps"])
            self.assertIn("谢拉格",updates[1]["updated"]["pending"])
