"""N20 复盘的缩小局面。测试不依赖本地战绩、截图或 Maa。"""
import unittest
from stronghold.live.replay_session import summarize
from stronghold.market.batch import batch_order
from stronghold.market.economy import evaluate
from stronghold.market.offer_value import gear_score
from stronghold.market.roll_policy import prepare, confirmed, replan_purchase
from stronghold.market.roll_targets import visible_combo
from stronghold.strategy.ratings import Ratings
from tests.test_auto_batch import yan, unit, view
from tests.test_economy import SAFE

CHEN = "赤刃明霄陈"


def game():
    s = dict(yan(), coins=13, round=11)
    s["roster"] = [u if u["name"] != CHEN else unit(50,"拉普兰德",u["pos"]) for u in s["roster"]]
    return s


def wind_pair():
    s = game()
    s["roster"] = [dict(u,elite=False) if u["name"]=="风絮" else u for u in s["roster"]]
    s["roster"].append(unit(57,"风絮",slot=2))
    return s


def plan(s,weights,**opt):
    return prepare(s,batch_order(s,dict(weights=weights,high=76,**opt)))


def decide(s,p,store):
    obs = view(s,store,frozen=False)
    return confirmed(p,obs,obs,0)


class RecordedTurns(unittest.TestCase):
    def test_full_board_first_finisher_and_veto(self):
        s=game()
        p=plan(s,{CHEN:100,"温蒂":85})
        self.assertEqual(p["occupied"],p["maxBoard"])
        self.assertTrue(p["table"][CHEN]["lineup"]["reserveFinisher"])
        shop=["-","温蒂","-",CHEN,"-","-"]
        d=decide(s,p,shop)
        self.assertEqual((d["op"],d["name"],d["slot"]),("buy",CHEN,4))
        self.assertNotEqual(decide(s,plan(s,{CHEN:0}),shop).get("name"),CHEN)
        self.assertNotIn("reserveFinisher",plan(yan(),{CHEN:100})["table"][CHEN]["lineup"])

    def test_wind_is_not_only_reward(self):
        s=wind_pair()
        p=plan(s,{"风絮":100})
        card=p["table"]["风絮"]
        self.assertEqual(card["lineup"]["role"],"叠层核心")
        self.assertFalse(card["lineup"]["triple"]["rewardOnly"])
        d=decide(s,p,["-","风絮","-","-","-","-"])
        self.assertTrue(d.get("promotion"),d.get("why"))

    def test_two_visible_plus_one_not_two_hypothetical_draws(self):
        s=game()
        p=plan(s,{"诗怀雅":100})
        store=["-","诗怀雅","-","诗怀雅","-","-"]
        d=decide(s,p,store)
        self.assertEqual(d["op"],"buy")
        combo=d["visibleCombo"]
        self.assertEqual((combo["total"],combo["net"],combo["tokens"]),(6,4,2))
        self.assertFalse(d.get("cycle"))
        post=dict(coins=s["coins"]-d["cost"],store=store.copy())
        post["store"][d["slot"]-1]="-"
        _,new=replan_purchase(s,p,d,post,slot=2)
        self.assertTrue(new["table"]["诗怀雅"]["merge"])
        self.assertEqual(new["coins"],10)  # 未核销的道具不是现金
        self.assertNotIn("visibleCombo",p["table"]["诗怀雅"])
        cards=["莱塔尼亚小鼓","诗怀雅","陨星","诗怀雅","拜松",dict(kind="empty")]
        result=evaluate(dict(p["economyState"],store=cards),SAFE)
        pair=[x["visibleCombo"] for x in result["offers"] if x["name"]=="诗怀雅"]
        self.assertEqual([x["net"] for x in pair],[4,4])

    def test_combo_cannot_spend_future_tokens_or_skip_guards(self):
        s=game()
        p=plan(s,{"诗怀雅":100},floor=3)
        card=p["table"]["诗怀雅"]
        store=["诗怀雅"]*2
        for context,offer,items,cash in [
            (p,card,store,8),(p,card,store[:1],11),(p,dict(card,model=0),store,11),
            (dict(p,bench=10),card,store,10),(dict(p,hireProgress=dict(remaining=None)),card,store,10),
            (dict(p,combat=dict(verdict="高危")),card,store,10)]:
            self.assertNotIn("visibleCombo",visible_combo(context,offer,items,cash))

    def test_paid_defense_and_mimic(self):
        s=wind_pair()
        weights={n:100 for n in ("蜂鸣器","歌利亚头盔","拟态物质","风絮")}
        p=plan(s,weights)
        for n in ("蜂鸣器","歌利亚头盔"):
            self.assertEqual(p["table"][n]["score"],0)
            self.assertNotEqual(decide(s,p,[n]+["-"]*5).get("name"),n)
        d=decide(s,p,["拟态物质"]+["-"]*5)
        self.assertEqual((d["op"],d["target"]),("buy","风絮"))
        self.assertEqual(decide(s,p,["拟态物质","风絮"]+["-"]*4)["name"],"风絮")
        q=Ratings(p["economyState"],SAFE)
        self.assertTrue(gear_score("拟态物质",q,["风絮","仇白"],4)["defer"])
        self.assertFalse(gear_score("蜂鸣器",q,[],0).get("defer"))
        self.assertTrue(plan(s,dict(weights,风絮=0))["table"]["拟态物质"]["reason"])

    def test_repeat_review_is_not_a_second_transaction(self):
        r=dict(round=10,coins=5,store=["至简"],roster="a",old=dict(op="review"),new=dict(op="buy"))
        audit=dict(total=dict(inputs=100,bySource=dict(autonomous=dict(inputs=10))))
        report=summarize([r,r],audit)
        self.assertEqual(report["new"]["automatic"],2)
        self.assertEqual(report["projection"]["estimated"],12)
        later=dict(r,coins=4,store=["拜松"])
        projection=summarize([r,later],audit)["projection"]
        self.assertEqual((projection["estimated"],projection["prefixEstimated"]),(14,12))

    def test_pair_sale_warns_of_two_cheaper_alternatives(self):
        from tests.test_low_cost_pairs import scene
        from stronghold.market.sale_value import sale_values, sale_warning
        s=scene("拜松","拜松","陨星","霜叶*")
        b=sale_values(Ratings(s,SAFE))
        chosen={a["index"] for a in b["rows"] if a["name"]=="拜松"}
        self.assertEqual(len(chosen),2)
        warn=sale_warning(b,chosen,buy="余",shortage=2)
        self.assertIn("保留低费对子",warn or "")
