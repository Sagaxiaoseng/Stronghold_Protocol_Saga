"""四合院决策、战前收尾和回执回归。全部局面都由本文件构造。"""
from copy import deepcopy
import unittest

from stronghold.autonomous.controller import placement, choose
from stronghold.autonomous.decision import _affordable_pair
from stronghold.autonomous.closing_equipment import pending_projection, preview
from stronghold.autonomous.game_state import GameState, new_round, Conflict
from stronghold.core.board import OPS
from stronghold.live.roll_runner import _same_target
from stronghold.market.closing_shop import (
    PROJECT, SCOPE, SHIELD, RATION, closing_offer, equipment_step, established,
)
from stronghold.market.roll_policy import freeze_target
from stronghold.market.sale_value import sale_values, sale_warning
from stronghold.strategy.ratings import Ratings, activated, counts
from tests.test_courtyard_strategy import SAFE, roll, table


START = "空弦* 华法琳* 雪猎 渡桥 镜匠 卡达"


def team(r=14):
    s = table("空弦* 华法琳* 雪猎* 霍尔海雅* 铃兰 遥 机械师 维什戴尔",
              map="m05", round=r, boss="boss_7", hidden="boss_16", level=6,
              custom={"维什戴尔": 6}, coins=0, layers={"灵巧": 149, "远见": 239, "精准": 286})
    cells = [(4,3), (2,1), (3,4), (3,2), (5,2), (3,3), (5,1), (4,4)]
    for u, pos in zip(s["roster"], cells):
        u.update(pos=list(pos), equipment=[])
    s["roster"][0]["equipment"] = ["灵巧涡轮手套", "变形同构体"]
    if r == 15:
        s["roster"][-1]["elite"] = True
    s["active"] = activated(counts(s["roster"]))
    return s


def equip_proof(s, act, layout):
    _, u = preview(s, act, layout)
    reading = dict(OPS[u["name"]]["unit"]["elite" if u["elite"] else "normal"],
                   name=u["name"], equipment=u["equipment"])
    return dict(verified=True, op=act["op"], revision=act["revision"],
                equipmentProof=dict(uid=u["uid"], at=u["pos"], reading=reading))


class Choices(unittest.TestCase):
    def test_sixth_level_uses_capped_rewards_and_honors_reserved_copies(self):
        from stronghold.core.shop import promotion_tier
        from stronghold.market.promotion import promotion
        from stronghold.market.roll_policy import prepare
        from stronghold.autonomous.decision import local_order
        from stronghold.autonomous.game_state import counters
        self.assertEqual([promotion_tier(i) for i in range(1,7)],[2,3,4,5,6,6])
        for wrong in (0,7,None,True):
            with self.assertRaises(ValueError):
                promotion_tier(wrong)
        s=team(15)
        s["coins"]=3
        s["roster"].extend(dict(name="渡桥",uid=i+8,slot=i,pos=None,elite=False,equipment=[])
                           for i in (1,2))
        def proposal():
            p=prepare(s,local_order(s,counters()))
            return p,p["table"]["渡桥"]
        p,card=proposal()
        info=promotion(p,card)
        self.assertEqual((info["ids"],info["tier"]),([9,10],6))
        self.assertFalse(promotion(dict(p,bench=10),card))
        for u in s["roster"][-2:]:
            u["benchOnly"]=True
        p,card=proposal()
        self.assertTrue(card["lineup"]["triple"]["benchOnly"])
        self.assertEqual(card["dynamic"],58)
        self.assertFalse(card["lineup"]["usable"])
        self.assertTrue(card["lineup"]["rewardOnly"])
        self.assertIsNone(promotion(p,card))

    def test_mid_pair_bonus_scales_with_cost_and_bench(self):
        s = table(START, round=10, level=5, coins=6)
        def bonus(state, n):
            q = Ratings(state, SAFE)
            return (q.next_copy(n)["lineup"].get("triple") or {}).get("retentionBonus", 0)
        self.assertGreater(bonus(s, "卡达"), bonus(s, "雪猎"))
        self.assertGreater(bonus(s, "雪猎"), 0)
        for change in (dict(coins=2), dict(round=13), dict(benchFull=True),
                       dict(life=3), dict(level=3), dict(route="自动")):
            with self.subTest(change=change):
                self.assertEqual(bonus(dict(s, **change), "卡达"), 0)
        self.assertGreater(bonus(table(START+" 雪猎", round=13, level=5, coins=3), "雪猎"), 0)

    def test_lock_without_resale_or_mandatory_refresh(self):
        s = table("空弦 华法琳 渡桥 拉普兰德* 卡达* 霜叶*", shop=["霍尔海雅"],
                  round=9, level=4, coins=1)
        p, a = roll(s)
        self.assertEqual((a["op"], a["name"], a["cost"]), ("freeze", "霍尔海雅", 0))
        self.assertIsNone(freeze_target(p, dict(s, frozen=True), 0))
        self.assertIsNone(freeze_target(dict(p, round=15), s, 0))
        p["orders"]["autoFreeze"] = False
        self.assertIsNone(freeze_target(p, s, 0))

    def test_last_shop_pair_uses_remaining_pool(self):
        s = table(START, round=10, level=5, coins=3, shop=[])
        p, _ = roll(s)
        p["combat"]["coverage"] = {"unguarded":[]}
        card = p["table"]["卡达"]
        card.update(dynamic=58, reason="", model=None)
        card["lineup"].update(usable=True,filler=False,triple=dict(missing=2,rewardOnly=False))
        amount, names = _affordable_pair(s,p)
        self.assertIn("卡达",names)
        self.assertGreater(amount,0)
        self.assertLess(amount,58-35-2*3)
        for key, val in (("model",0),("cost",3),("reason","本局禁用")):
            plan=deepcopy(p)
            plan["table"]["卡达"][key]=val
            self.assertNotIn("卡达",(_affordable_pair(s,plan) or (0,[]))[1])
        self.assertIsNone(_affordable_pair(dict(s,round=14),p))

    def test_protect_terminal_on_bench_and_last_trio(self):
        s = table(START.replace("镜匠","拉普兰德")+" 维什戴尔* 机械师 铃兰 遥 维什戴尔", level=5, round=13,
                  custom={"维什戴尔":6})
        b = sale_values(Ratings(s,SAFE))
        for i, name in ((6,"维什戴尔"),(7,"机械师"),(8,"铃兰")):
            self.assertIn(name, sale_warning(b,{i}, make_space=True))
        self.assertNotIn("终端",sale_warning(b,{10},make_space=True) or "")
        s["roster"][4]["name"]="镜匠"
        # 有另一位协防前排时，机械师的出售仍要估值，但无需按唯一搭档拦截。
        self.assertNotIn("机械师",sale_values(Ratings(s,SAFE))["protect"])

    def test_sell_then_merge_keeps_the_same_entities(self):
        card = dict(op="buy", kind="unit", name="雪猎", cost=3, slot=3, merge=True,
                    promotion=dict(ids=[2,5], field=1, tier=6))
        before = dict(card,spaceSale={"uid":10,"recheckSolo":True})
        self.assertTrue(_same_target(before,card))
        for change in (dict(slot=2),dict(cost=4),dict(merge=False),
                       dict(promotion=None),dict(spaceSale={"uid":77}),
                       dict(promotion=dict(card["promotion"],ids=[2,3])),
                       dict(promotion=dict(card["promotion"],tier=5))):
            self.assertFalse(_same_target(before,dict(card,**change)))


class Endgame(unittest.TestCase):
    def test_ration_for_incoming_suzuran_requires_coverage_then_actual_deployment(self):
        from unittest.mock import patch
        from stronghold.autonomous.decision import _ration_fit
        s=team(15)
        s["coins"]=2
        s["roster"][4].update(pos=None,slot=1,deploy=False)
        card=closing_offer(s,RATION,2)
        self.assertIsNone(card["targetPos"])
        trial=dict(risk=["临界","临界"],suzuran=[dict(uid=5,skill3Hit=True)])
        with patch("stronghold.strategy.end_turn.closing",return_value=trial):
            self.assertTrue(_ration_fit(s,card))
            self.assertFalse(_ration_fit(dict(s,remainingSeconds=12),card))
            self.assertFalse(_ration_fit(s,dict(card,targetUid=3)))
            self.assertFalse(equipment_step(dict(s,inventory=[RATION]),trial))
            trial["suzuran"][0]["skill3Hit"]=False
            self.assertFalse(_ration_fit(s,card))
        s["roster"][4].update(benchOnly=True)
        self.assertFalse(closing_offer(s,RATION,2))

    def test_two_incoming_wards_only_swap_one_before_replanning(self):
        from stronghold.autonomous.recall import propose
        s=team(15)
        ward=s["roster"][5]
        s["roster"].append(dict(ward,uid=9,slot=5,pos=None))
        ward.update(name="Mon3tr")
        s["roster"][4].update(pos=None,slot=4)
        s["reconstructions"]=[dict(owner=6,pos=[5,3])]
        plan=dict(movingBoss={"required":1},finishers=[dict(hit=True)],
                  units=[[2,"华法琳",2,1,"右"],[5,"铃兰",3,1,"左"],[9,"遥",4,3,"右"]])
        a=propose(s,plan)
        self.assertEqual((a["uid"],a["slot"],a["src"]),(9,5,[3,3]))
        s["roster"][-1].update(benchOnly=True)
        self.assertEqual(propose(s,plan)["uid"],5)
        s["roster"][4].update(keep=True)
        self.assertIsNone(propose(s,plan))

    def test_last_replace_preserves_space_for_the_extra_marker(self):
        from stronghold.core.board import Board
        from stronghold.strategy.move_plan import reserve_last, space_ok
        board=Board("m05")
        roster=[dict(uid=1,name="拉普兰德",pos=[5,1],facing="右"),
                dict(uid=2,name="机械师",slot=3)]
        raw=[dict(op="bench",uid=1,name="拉普兰德",src=(5,1),dest=None),
             dict(op="deploy",uid=2,name="机械师",src=None,dest=(5,4),facing="下")]
        plan=reserve_last(board,roster,raw)
        self.assertEqual([p["op"] for p in plan],["move","replace"])
        self.assertEqual((plan[0]["dest"],plan[1]["other"]),((5,4),1))
        self.assertTrue(space_ok(roster,plan,reserved=8,final=True))
        self.assertFalse(space_ok(roster,plan,reserved=9,final=True))
        self.assertFalse(space_ok(roster,plan+[dict(op="turn")],reserved=8,final=True))
        self.assertTrue(space_ok(roster,plan+[dict(op="turn")],reserved=8))
        self.assertEqual(reserve_last(board,[dict(roster[0],fixed=True),roster[1]],raw),raw)

    def test_reserve_needs_a_unique_owner_and_two_confirmations(self):
        from stronghold.strategy.move_plan import mechanic_slot
        s=team(15)
        s["roster"].append(dict(name="拉普兰德",uid=9,pos=[5,1],facing="右",equipment=[]))
        s["roster"][6].update(pos=None,slot=3,facing=None,deploy=False)
        for i,slot in enumerate((1,2,5,6,7,8,9,10)):
            s["roster"].append(dict(uid=10+i,slot=slot,name="卡达",pos=None))
        g=GameState.start(s)
        after=deepcopy(g.data)
        after["roster"][6].update(pos=[5,1],facing="下",slot=None)
        after["roster"][8].update(pos=None,slot=3,facing=None)
        after["mechanicReserve"]=dict(owner=7,slot=4)
        units=[[u["uid"],u["name"],*u["pos"],u["facing"]] for u in after["roster"] if u.get("pos")]
        g.phase="deploy"
        g.issue(dict(op="place",revision=g.revision,units=units))
        receipt=dict(op="place",revision=g.revision,verified=True,state=after)
        proof=dict(owner=7,slot=4,checks=2)
        for bad in ({},dict(proof,checks=1),dict(proof,owner=8),dict(proof,slot=1)):
            with self.assertRaises(Conflict):
                g.commit(dict(receipt,reserveProof=bad))
            self.assertNotIn("mechanicReserve",g.data)
        for change in (dict(slot=3),dict(slot=0),dict(owner=8)):
            with self.assertRaises(Conflict):
                GameState.start(dict(after,mechanicReserve={**after["mechanicReserve"],**change}))
        g.commit(dict(receipt,reserveProof=proof))
        self.assertEqual(mechanic_slot(g.data),{("机械师",7):4})
        self.assertEqual(len(g.data["roster"]),17)

    def test_extra_marker_never_accepts_single_or_wrong_frame(self):
        try:
            import numpy as np
            from stronghold.live.auto_place import confirm_reserve
        except ModuleNotFoundError as exc:
            if exc.name in ("numpy","cv2"):
                self.skipTest("缺少可选识别依赖")
            raise
        from unittest.mock import patch,Mock
        loc={k:k for k in range(1,10)}
        loc[20]=(5,4)
        ok=np.zeros((120,120,3),np.uint8)
        ok[45:59,66:80]=[0,127,220]
        bad=np.zeros_like(ok)
        with patch("stronghold.live.auto_place.check_markers",return_value={10:(100,100)}):
            for a,b in ((ok,bad),(bad,ok),(ok,ok)):
                mover=Mock()
                mover.stable.side_effect=[(None,a),(None,b)]
                if a is ok and b is ok:
                    self.assertEqual(confirm_reserve(mover,loc,20)[0],dict(owner=20,slot=10))
                else:
                    with self.assertRaises(ValueError):
                        confirm_reserve(mover,loc,20)
            for owner,where in ((2,loc),(20,{**loc,99:10}),(20,{k:v for k,v in loc.items() if k!=1})):
                with self.assertRaises(ValueError):
                    confirm_reserve(Mock(),where,owner)

    def test_swap_and_summon_disappearance_are_one_transaction(self):
        from stronghold.autonomous.recall import propose
        s = team(15)
        s["roster"].append(dict(s["roster"][5],uid=9,slot=5,pos=None))
        s["roster"][5].update(name="Mon3tr")
        s["reconstructions"]=[dict(owner=6,pos=[5,3])]
        g=GameState.start(s)
        g.phase="deploy"
        choice=choose(g)
        a=choice.action
        self.assertEqual((a["op"],a["owner"],a["uid"]),("recall",6,9))
        for args in (dict(round=14),dict(remainingSeconds=8),dict(reconstructions=[])):
            self.assertFalse(propose(dict(s,**args),choice.payload["formation"]))
        g.issue(a)
        proof=dict(owner=6, uid=9, slot=5, at=[3,3], facing=a["facing"],gone=[5,3],occupancyChecks=2)
        rec=dict(verified=True, op="recall", revision=g.revision)
        for key,val in (("gone",[4,3]), ("occupancyChecks",1), ("uid",7), ("slot",6)):
            with self.assertRaises(Conflict):
                g.commit(dict(rec,recallProof={**proof,key:val}))
            self.assertTrue(g.data["reconstructions"])
        g.commit(dict(rec,recallProof=proof))
        self.assertEqual((g.phase,g.data["reconstructions"]),("deploy",[]))
        self.assertEqual(g.data["roster"][5]["slot"],5)
        self.assertEqual(g.data["roster"][-1]["pos"],[3,3])
        self.assertEqual(choose(g).action["op"],"place")

    def test_project_is_not_a_final_round_upgrade(self):
        s = team()
        self.assertTrue(established(s))
        self.assertEqual(closing_offer(dict(s,coins=3),PROJECT,2)["target"], "维什戴尔")
        self.assertFalse(closing_offer(dict(s,coins=3,round=13),PROJECT,2))
        self.assertFalse(closing_offer(dict(s,coins=12,round=15),PROJECT,2))
        self.assertFalse(closing_offer(dict(s,coins=12,inventory=[PROJECT]),PROJECT,2))

    def test_projection_requires_real_receipt(self):
        s = team()
        u = s["roster"][-1]
        u["equipment"]=[PROJECT]
        before = new_round(s,dict(round=15,level=6,coins=11,life=13,actualDifficulty=20,hidden="boss_16"))
        g = GameState.start(before)
        a = dict(pending_projection(g.data),revision=g.revision)
        g.issue(a)
        receipt = equip_proof(g.data,a,None)
        bad = deepcopy(receipt)
        bad["equipmentProof"]["reading"]["equipment"]=[PROJECT]
        with self.assertRaises((ValueError,Conflict)):
            g.commit(bad)
        self.assertFalse(g.data["roster"][-1]["elite"])
        g.commit(receipt)
        self.assertTrue(g.data["roster"][-1]["elite"])
        self.assertEqual(g.data["roster"][-1]["copies"],1)
        self.assertNotIn("projectionDue",g.data)

    def test_equipment_is_not_assumed_or_repeated(self):
        s = team(15)
        s["inventory"]=[SCOPE,SHIELD,RATION]
        layout = dict(finishers=[dict(uid=8,hit=True)],scopePossible=[8],
                      suzuran=[dict(uid=5,skill3Hit=True)])
        g = GameState.start(s)
        g.phase, g.formation="ready",layout
        for idx, name in [(3,RATION),(4,SHIELD),(5,SCOPE)]:
            a = dict(equipment_step(g.data,layout),revision=g.revision)
            self.assertEqual((a["index"],a["item"]),(idx,name))
            g.issue(a)
            good=equip_proof(g.data,a,layout)
            bad=deepcopy(good)
            bad["equipmentProof"]["uid"]=100
            with self.assertRaises(Conflict):
                g.commit(bad)
            self.assertIn(name,g.data["inventory"])
            g.commit(good)
        self.assertFalse(g.data["inventory"])
        self.assertFalse(equipment_step(g.data,layout))
        self.assertFalse(equipment_step(dict(s,inventory=[SCOPE]),dict(layout,scopePossible=[])))
        self.assertFalse(equipment_step(dict(s,inventory=[RATION,RATION]),layout))

    def test_fin_calls_for_contact_not_a_static_giant(self):
        s = team(15)
        s["inventory"]=[SCOPE]
        p = placement(s).payload["formation"]
        boss = p["movingBoss"]
        self.assertEqual(boss["lane"],"下")
        self.assertEqual(boss["blocker"],p["contacts"]["下"][0])
        self.assertNotEqual(boss["guard"],boss["estimatedContact"])
        self.assertIn(8,p["precisionTargets"])
        self.assertTrue(any(u["uid"]==8 and u["hit"] and u["agile"] and not u["scope"]
                            for u in p["finishers"]))
        self.assertGreater(boss["fallbackHits"][8],0)
        measured = placement(dict(s,bossStop=[5,1])).payload["formation"]
        self.assertFalse(measured.get("movingBoss"))

    def test_blue_max_level_and_conflicts(self):
        try:
            import numpy as np
            from stronghold.live.live_vision import Vision
        except ModuleNotFoundError as exc:
            if exc.name in ("numpy","cv2"):
                self.skipTest("缺少可选识别依赖")
            raise

        class Reader:
            def __init__(self, label, numeral):
                self.lines = iter((label,numeral))
            def line(self, image):
                return next(self.lines, ("",0))

        frame = np.zeros((720,1152,3),np.uint8)
        frame[603:629,153:183]=220
        frame[603:629,158:161]=10
        frame[659:678,134:202]=[240,90,80]
        for label,numeral,ok in [(("已满级",.99),("VI",.98),True),
                                 (("已满级",.99),("V",.98),False),
                                 (("已满级",.99),("VI",.65),False),
                                 (("已满级",.70),("VI",.98),False),
                                 (("确认升级",.99),("VI",.98),False)]:
            o=dict(issues=[])
            with self.subTest(label=label,numeral=numeral):
                Vision(Reader(label,numeral)).level_shop(frame,frame,o)
                self.assertEqual(bool(o.get("maxLevel")),ok)
                if ok:
                    self.assertEqual((o.get("level"),len(o["store"])),(6,6))
                else:
                    self.assertTrue(o["issues"])
                    self.assertNotEqual(o.get("level"),6)
