"""气流图两局回归。仅用构造的公开局面和内存回执，不依赖战绩缓存或游戏窗口。"""
from copy import deepcopy
from unittest import TestCase

from tests.test_autonomous import initial, unit, view, double
from stronghold.autonomous.controller import choose, coverage_gaps
from stronghold.autonomous.decision import shop_view
from stronghold.autonomous.game_state import GameState, Conflict, new_round
from stronghold.autonomous.receipt_audit import _adjacent_solo, _receipt
from stronghold.autonomous.replay import projected_roster
from stronghold.combat.boss_position import project_binding
from stronghold.core.board import Board
from stronghold.market.hire_budget import fresh_refund, gift_quote
from stronghold.market.roll_policy import prepare, purchase_state
from stronghold.strategy.end_turn import formation_plan
from stronghold.strategy.lane_support import bends
from stronghold.strategy.move_plan import space_ok


def yan(**values):
    s = initial(map="m05", boss="boss_12", previousRoute="炎灵巧", types=["持续", "折射"],
                bans=["阿戈尔", "萨尔贡", "叙拉古", "维多利亚", "谢拉格", "精准", "坚守", "远见", "不屈", "奥术"])
    return dict(s, **values)


def field(name, uid, x, y, face="右", elite=False):
    return unit(name, uid, pos=[x, y], facing=face, elite=elite)


def mid():
    return yan(round=12, life=16, level=4, coins=13, upgradeCost=10, scouted="confirmed",
               seen={"12": ["enemy_1043_zomsbr", "enemy_1061_zomshd", "enemy_10124_uashld_2"]},
               layers={"灵巧":117,"奇迹":80,"聚合":110,"炎":122,"坚守":2},
               birdcages=[[3,2],[3,3],[3,4]],
               roster=[field("折桠",2,5,3,elite=True), field("卡达",1,5,2,elite=True),
                       field("云迹",8,6,1,elite=True), field("镜匠",5,2,1,elite=True),
                       field("余",15,3,1), field("风絮",13,4,3,"下",True), field("仇白",25,5,1,"上"),
                       field("夜莺",26,4,4,"下"), unit("星极",6,2,elite=True), unit("陨星",7,8),
                       unit("海沫",10,10), unit("真理",18,7), unit("诗怀雅",19,9), unit("真理",20,5),
                       unit("维伊",22,3), unit("仇白",27,4)])


def frame(s, names):
    return view(s, names, free=s["free"], upgradeCost=s["upgradeCost"],
                birdcages=s.get("birdcages"))


def shop_game(s, cards):
    obs = frame(s, cards)
    return GameState.start(shop_view(s, *double(obs))), obs


ETHAN = ["奥术法阵","黑键","铸铁","奥尔佳","伊桑","伊桑"]
WEEDY = ["虹彩活血饮料","W","星源","温蒂","赫拉格","诗怀雅"]


class ShopReview(TestCase):
    def test_lock_then_compare_real_followup(self):
        s = yan(round=1, coins=0, roster=[field("卡达",1,2,2),field("折桠",2,5,3),field("折桠",3,2,1)])
        names = ["随身身份牌","地灵","野鬃","霜叶"]
        g, obs = shop_game(s, names)
        d = choose(g, double(obs))
        self.assertEqual((d.action["op"], d.action["cost"]), ("freeze", 0))
        g.issue(d.action)
        g.commit(dict(op="freeze", revision=0, verified=True, state=dict(g.data, frozen=True)))
        self.assertEqual(g.data["lockIntent"]["slot"], 4)
        nxt = dict(obs, round=2, coins=5, upgradeCost=4)
        game = GameState.start(new_round(g.data, nxt))
        pick = choose(game, double(nxt))
        self.assertEqual((pick.action["op"],pick.action["name"],pick.action["cost"]), ("buy","霜叶",2))
        self.assertIn("上轮锁定", pick.action["why"])
        self.assertEqual(game.data["coins"], 5)
        changed = frame(dict(s, round=2, coins=5), [*names[:-1],"卡达"])
        self.assertNotIn("lockIntent", new_round(g.data, changed))
        self.assertNotIn("lockIntent", new_round(game.data, dict(nxt,round=3)))

    def test_ambiguous_gift_is_neither_cash_nor_a_blind_sale(self):
        g, obs = shop_game(mid(), ETHAN)
        before = deepcopy(g.data)
        d = choose(g, double(obs))
        self.assertEqual((d.action["op"],d.action["name"]), ("review","伊桑"))
        quote = d.action["proposal"]
        self.assertEqual((quote["afterBuy"],quote["afterSale"]), (10,11))
        self.assertEqual(quote["gain"], {"聚合":4, "炎":4})
        self.assertEqual(quote["ifGift"], quote["gain"])
        self.assertIn("仇白", quote["triples"])
        self.assertFalse(d.payload)
        self.assertEqual(before,g.data)

    def test_even_trade_only_after_full_receipt(self):
        g, obs = shop_game(mid(), WEEDY)
        d = choose(g, double(obs))
        self.assertEqual((d.action["op"],d.action["name"],d.action["cycle"]), ("buy","温蒂",True))
        before = deepcopy(g.data)
        plan = prepare(before,d.payload["order"])
        after = frame(before, [*WEEDY[:3],"-",*WEEDY[4:]])
        updated,_ = purchase_state(before,plan,d.payload["card"],after,slot=6,cycled=True)
        g.issue(d.action)
        receipt = dict(op="buy",revision=0,state=updated,verified=True)
        with self.assertRaises(Conflict):
            g.commit(dict(receipt,state=dict(updated,coins=12)))
        g.commit(receipt)
        self.assertEqual((g.data["coins"],g.data["hires"],g.turn["sales"]), (13,1,1))
        self.assertEqual(g.data["roster"],before["roster"])
        self.assertEqual(g.data["layers"],before["layers"])

    def test_trade_limits_and_no_advance_spending(self):
        g, obs = shop_game(mid(), WEEDY)
        plan = prepare(g.data, choose(g,double(obs)).payload["order"])
        w = plan["table"]["温蒂"]
        self.assertIsNotNone(fresh_refund(plan,w))
        self.assertIsNone(fresh_refund(dict(plan,bench=10),w))
        self.assertIsNone(fresh_refund(dict(plan,orders=dict(plan["orders"],maxTrades=0)),w))
        self.assertIsNone(fresh_refund(dict(plan,coins=2),w))
        for k,v in {"hires":8, "life":3, "remainingSeconds":9, "benchFull":True,
                    "roster":g.data["roster"]+[unit("温蒂",33,6)]}.items():
            with self.subTest(k=k):
                self.assertIsNone(fresh_refund(dict(plan,economyState=dict(g.data,**{k:v})),w))
        self.assertIsNone(fresh_refund(plan,dict(w, model=0)))
        self.assertIsNone(fresh_refund(plan,dict(w, cost=2)))
        self.assertIsNone(gift_quote(dict(plan,coins=11),plan["table"]["伊桑"]))
        self.assertIsNone(gift_quote(dict(plan,economyState=dict(g.data,hires=7)),plan["table"]["伊桑"]))
        self.assertIsNone(gift_quote(plan,dict(plan["table"]["伊桑"], excluded=True)))
        self.assertIsNotNone(gift_quote(plan, plan["table"]["吉星"]))

    def test_refresh_proof_rejects_skipped_versions(self):
        old = dict(time=2,id="R02_1",decision=dict(op="roll",cost=1),obs=dict(round=2))
        nxt = dict(time=5,id="R02_2",decision=dict(op="buy",name="霜叶",cost=2),obs=dict(round=2,coins=4))
        a = dict(phase="shop",round=2,revision=3,action=old["decision"],started=1,time=3,
                 nextPhase="shop",status="verified",after=dict(balance=4))
        b = dict(a,revision=4,action=nxt["decision"],started=4,time=6)
        self.assertEqual(_adjacent_solo([old,nxt],[a,b],0),nxt)
        for changed in (dict(b,revision=5),dict(b,started=6),dict(b,round=3)):
            self.assertIsNone(_adjacent_solo([old,nxt],[a,changed],0))
        self.assertIsNone(_adjacent_solo([old,nxt],[dict(a,status="review"),b],0))

    def test_promotion_proof_rejects_different_reward(self):
        g, _ = shop_game(mid(), WEEDY)
        action = dict(op="buy",name="温蒂",kind="unit",promotion=dict(ids=[41,42]),cost=3)
        events = [dict(bought="温蒂",verified=True,promotion=action["promotion"],choices=["锏","余"]),
                  dict(rewardChoice=dict(name="锏",index=0)),dict(rewardReceipt="余",slot=6,verified=True),
                  dict(reward="锏",checkpoint=g.data)]
        with self.assertRaisesRegex(Conflict,"合成三选一"):
            _receipt(g,action,events,None)


class FormationReview(TestCase):
    def test_artillery_and_besiegers_cover_air_without_skills(self):
        from stronghold.strategy.ratings import role
        for name in ("陨星", "W", "菲亚梅塔", "截云", "早露", "提丰"):
            self.assertTrue(role(name, False)[5], name)
        for name in ("镜匠", "迷迭香", "风絮", "夜莺"):
            self.assertFalse(role(name, True)[5], name)

    def test_bends_exclude_wall_and_other_maps(self):
        route = {"上":.4,"下":.6}
        self.assertEqual([p for p,_ in bends(Board("m05"),route)], [(5,4),(3,1)])
        self.assertFalse(bends(Board("m04"),route))
        self.assertFalse(bends(Board("m05"),{}))

    def test_air_wave_needs_two_separate_sources(self):
        s = initial(map="m05", round=10, level=4, life=5, types=["飞行","复苏"],
                    seen={"10":["enemy_1005_yokai_2", "enemy_1005_yokai_3", "enemy_9009_acfort"]},
                    roster=[field("卡达",3,5,4,"下"),field("陨星",6,2,1),field("华法琳",9,2,2),
                            field("空弦",14,3,1,elite=True),field("霍尔海雅",16,3,2),
                            field("夜莺",17,2,4),field("灵知",18,5,2,"左"),field("溯光星源",19,3,3)])
        p = formation_plan(s)
        self.assertFalse(p["before"]["laneSupport"]["air"]["end"])
        report = p["after"]["laneSupport"]["air"]
        self.assertGreaterEqual(len(report["end"]),2)
        self.assertTrue(report["both"] and report["high"] and report["spread"])
        self.assertTrue(coverage_gaps(s,p["before"]))
        self.assertFalse(coverage_gaps(s,p["after"]))
        projected_roster(s,p)

    def test_only_heavy_air_needs_a_third_shooter(self):
        from stronghold.strategy.ratings import Ratings
        from tests.test_economy import SAFE
        s = GameState.start(initial(round=7,level=3,roster=[field("卡达",1,2,2),field("陨星",2,2,3)])).data
        self.assertFalse(Ratings(s,dict(SAFE,enemyMix=dict(air=.25))).shortage["air"])
        self.assertTrue(Ratings(s,dict(SAFE,enemyMix=dict(air=1))).shortage["air"])
        s["roster"].append(field("空弦",3,3,1))
        self.assertFalse(Ratings(GameState.start(s).data,dict(SAFE,enemyMix=dict(air=1))).shortage["air"])

    def test_both_corners_and_no_withdrawal_with_full_bench(self):
        s = mid()
        s["roster"].extend([unit("夏栎",32,1),unit("风絮",33,6)])
        p = formation_plan(s)
        r = p["after"]["laneSupport"]["ground"]
        self.assertTrue(r["bendFire"] and r["crossFire"] and r["rearFire"] and r["healed"])
        self.assertTrue(space_ok(s["roster"], p["steps"]))
        self.assertFalse(space_ok(s["roster"], [dict(op="turn")]))
        self.assertFalse(space_ok(s["roster"], [dict(op="bench")]))
        self.assertFalse(space_ok(s["roster"][:-1], [dict(op="turn")],reserved=1))
        projected_roster(s,p)
        with self.assertRaisesRegex(Conflict,"没有空余整备位"):
            projected_roster(s,dict(p,steps=[dict(op="turn")]))

    def test_one_life_needs_distinct_front_and_rear(self):
        s = initial(round=11,level=5,life=1,map="m05",types=["飞行","复苏"],
                    seen={"11":["enemy_1116_liprr_2","enemy_1119_vofsd"]},
                    roster=[field("夜莺",17,2,4),field("空弦",14,3,4,elite=True),field("灵知",18,4,4,"下"),
                            field("镜匠",1,5,4,"下",True),field("陨星",6,2,3),field("溯光星源",19,3,3),
                            field("华法琳",9,2,2),field("霍尔海雅",16,3,2),
                            unit("云迹",10,2),unit("卡达",3,4),unit("角峰",8,1)])
        p = formation_plan(s)
        self.assertTrue(coverage_gaps(s,p["before"]))
        r = p["after"]["laneSupport"]["ground"]
        self.assertTrue(r["rear"] and r["rearFire"] and r["healed"])
        rear = next(i for i,n,x,y,d in p["units"] if (x,y)==r["rear"])
        self.assertNotIn(rear,[v[0] for v in p["after"]["contacts"].values()])
        self.assertFalse(coverage_gaps(s,p["after"]))
        projected_roster(s,p)

    def test_net_without_acid_rain_rescuers_and_range(self):
        s = yan(round=14,level=5,life=9,hires=2, layers={"炎":179,"聚合":155,"灵巧":152,"奇迹":95},
                birdcages=[[3,2],[3,3],[3,4]],roster=[
                field("云迹",8,6,1,elite=True),field("镜匠",5,2,1,elite=True),field("余",15,3,1),
                field("风絮",13,4,3,"下",True),field("仇白",25,5,1,"上",True),field("夜莺",26,4,4,"下"),
                field("仇白",31,5,3,"上"),field("赤刃明霄陈",32,5,2)])
        self.assertFalse(project_binding(s,((8,3),(3,5))))
        self.assertTrue(project_binding(dict(s,bossStop=(9,2)),((8,3),(3,5))))
        p = formation_plan(s)
        self.assertTrue(coverage_gaps(s,p["before"]))
        self.assertFalse(coverage_gaps(s,p["after"]))
        self.assertFalse(p["after"]["survival"]["acidRain"])
        for row in p["after"]["survival"]["web"]:
            self.assertNotIn(row["uid"],row["rescuers"])
            if row["core"]:
                self.assertTrue(row["healed"] and row["rescuers"])
        chen = next(r for r in p["after"]["finishers"] if r["name"]=="赤刃明霄陈")
        self.assertTrue(chen["agile"] and chen["hit"])
        _, issues = projected_roster(s,p)
        self.assertNotIn("同名换位", issues)
