"""P0 的确定性测试。只使用内存观察和临时目录，不初始化游戏或 Maa。"""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from stronghold.autonomous.controller import choose,opening_plan,Controller
from stronghold.autonomous.game_state import GameState,Conflict
from stronghold.autonomous.decision import shop_view
from stronghold.core.board import RULES,shop
from copy import deepcopy

def initial(**kw):
    s=dict(mode="个人20",actualDifficulty=20,round=1,level=1,life=23,coins=7,protocol="小贾斯汀",
           map="m04",types=["飞行","复苏"],bans=["卡西米尔","谢拉格","莱塔尼亚","阿戈尔","维多利亚",
           "助力","远见","突袭","不屈","奥术"],custom={"赤刃明霄陈":5},boss="boss_2",hidden="boss_14",
           hires=0,free=0,layers={},roster=[],upgradeCost=5,inventory=[],store=[])
    s.update(kw)
    return s


def unit(name="拉普兰德", uid=1, slot=1, pos=None, **kw):
    u=dict(name=name,uid=uid,pos=pos,elite=False,equipment=[],facing="右")
    if not pos:
        u["slot"]=slot
    return dict(u,**kw)


def view(s,cards=("盟约之币","霜叶","拉普兰德","艾丝黛尔"),**kw):
    store=[dict(slot=i,kind="empty") if n=="-" else
           dict(slot=i,kind="equipment" if n in shop.GEAR else "operator",name=n,score=.99)
           for i,n in enumerate(cards,1)]
    v={k:s[k] for k in ("round","life","coins","actualDifficulty","level")}
    v.update(screen="shop",store=store,remaining=RULES["maxBoard"]-sum(bool(u.get("pos")) for u in s["roster"]),
             frozen=False,coinSlots=[],issues=[])
    v.update(kw)
    return v


def double(frame):
    return deepcopy(frame),deepcopy(frame)


def purchase(g):
    frames=double(view(g.data))
    choice=choose(g,frames)
    g.data=shop_view(g.data,*frames)
    g.issue(choice.action)
    state=deepcopy(g.data)
    state.update(hires=1,coins=g.data["coins"]-2,layers={"叙拉古":3})
    state["roster"].append(unit(uid=g.max_uid+1,slot=1))
    state["store"][2]=dict(slot=3,kind="empty")
    return dict(revision=g.revision,op="buy",verified=True,state=state)


class StateTests(TestCase):
    def test_input_is_copied_and_active_rebuilt(self):
        s=initial(active={"炎":99})
        g=GameState.start(s)
        s["layers"]["炎"]=500
        self.assertEqual(g.data["layers"],{})
        self.assertFalse(g.data["active"])

    def test_invalid_identity_or_position(self):
        for roster in ([unit(),unit(slot=2)], [unit(),unit(uid=2)], [unit("不存在")],
                       [unit(pos=[0,1])], [unit(slot=11)], [unit(pos=[1,2],uid=-1)]):
            with self.subTest(roster=roster), self.assertRaises(Conflict):
                GameState.start(initial(roster=roster))

    def test_sync_compatible_and_same_round_count(self):
        g=GameState.start(initial())
        g.turn.update(dry=2,rolls=3)
        g.sync(initial(hires=1,roster=[unit(uid=15)]))
        self.assertEqual(g.turn["dry"],2)
        with self.assertRaises(Conflict):
            g.sync(initial())
        for bad in (initial(round=3),initial(map="m01"),initial(round=2,types=[])):
            with self.assertRaises(Conflict):
                g.sync(bad)
        g.sync(initial(round=2))
        self.assertEqual(g.max_uid,15)
        self.assertEqual(g.turn["rolls"],0)
        self.assertEqual(g.past[0]["rolls"],3)

    def test_manual_sync_preserves_confirmed_boss_but_not_enemy_preview(self):
        g=GameState.start(initial(closed=[[2,3]],hornUses=1,wave="old"))
        next_round=initial(round=2)
        for k in ("boss","hidden","types","bans","custom"):
            del next_round[k]
        g.sync(next_round)
        self.assertEqual(g.data["boss"],"boss_2")
        self.assertEqual(g.data["hidden"],"boss_14")
        self.assertEqual(g.data["closed"],[[2,3]])
        self.assertEqual(g.data["hornUses"],1)
        self.assertNotIn("wave",g.data)

    def test_commit_once(self):
        g=GameState.start(initial())
        r=purchase(g)
        self.assertEqual(g.data["coins"],7)
        g.commit(r)
        r["state"]["coins"]=0
        self.assertEqual(g.data["coins"],5)
        self.assertEqual(g.data["hires"],1)
        self.assertEqual(g.turn["buys"],1)
        self.assertEqual(g.data["layers"],{"叙拉古":3})
        self.assertEqual(g.layer_rounds,{"叙拉古":1})
        with self.assertRaises(Conflict):
            g.commit(r)
        with self.assertRaises(Conflict):
            g.issue(dict(revision=0,op="close"))

    def test_failed_purchase_is_atomic(self):
        g=GameState.start(initial())
        r=purchase(g)
        old=deepcopy(g)
        for bad in (dict(r,revision=1), dict(r,verified=False), dict(r,op="roll"),
                    dict(r,sales=[dict(uid=11,name="镜匠",refund=1)]),
                    *(dict(r,state=dict(r["state"],**changes)) for changes in
                      [dict(coins=4),dict(store=g.data["store"]),dict(hires=0),
                       dict(roster=[unit(pos=[1,1])]),dict(inventory=["拟态物质"]),
                       dict(free=2),dict(roster=[unit("卡达")])])):
            with self.assertRaises(Conflict):
                g.commit(bad)
            self.assertEqual(old,g)

    def test_same_name_swap_is_detected(self):
        g=GameState.start(initial(roster=[unit("卡达",2,2),unit("卡达",3,3)]))
        g.data["store"]=view(g.data)["store"]
        g.issue(dict(revision=0,op="buy",slot=3,name="拉普兰德",kind="unit",cost=2))
        state=deepcopy(g.data)
        state.update(coins=5,hires=1)
        state["store"][2]=dict(slot=3,kind="empty")
        state["roster"].append(unit(uid=4))
        state["roster"][0]["slot"],state["roster"][1]["slot"]=3,2
        with self.assertRaises(Conflict):
            g.commit(dict(revision=0,op="buy",verified=True,state=state))

    def test_actually_confirm_free_refresh(self):
        s=initial(free=1)
        s["store"]=view(s)["store"]
        g=GameState.start(s)
        g.issue(dict(op="roll",revision=0,cost=0))
        receipt=dict(op="roll",verified=True,revision=0,state=dict(s,free=0))
        with self.assertRaises(Conflict):
            g.commit(receipt)
        receipt["state"]["store"]=view(s,["-","霜叶","拉普兰德","镜匠"])["store"]
        g.commit(receipt)
        self.assertEqual(g.turn["rolls"],1)
        self.assertEqual(g.turn["dry"],0)

    def test_checkpoint_does_not_repeat_purchase(self):
        with TemporaryDirectory() as folder:
            path=Path(folder)/"checkpoint.json"
            g=GameState.start(initial())
            purchase(g)
            g.save(path)
            g=GameState.restore(path)
            self.assertEqual(g.pause["category"],"receipt")
            self.assertEqual(choose(g).action["op"],"review")
            g.sync(initial(coins=5,hires=1,roster=[unit()]))
            self.assertIsNone(g.pause)
            self.assertIsNone(g.pending)
            self.assertEqual(g.revision,1)

    def test_end_requires_observed_result(self):
        g=GameState.start(initial(round=15))
        g.phase="battle"
        g.issue(dict(revision=0,op="watch"))
        for end in (dict(screen="shop"),dict(screen="result",outcome="未知")):
            with self.assertRaises(Conflict):
                g.commit(dict(op="watch",revision=0,verified=True,view=dict(end,watchedRound=15)))
        g.commit(dict(op="watch",revision=0,verified=True,
                      view=dict(screen="result",watchedRound=15,outcome="模拟中断",passed=14)))
        self.assertFalse(g.result["won"])
        self.assertEqual(choose(g).action["op"],"finished")
        with self.assertRaises(Conflict):
            g.sync(initial(round=15))

    def test_scoped_round_fields(self):
        g=GameState.start(initial(layers={"炎":20,"灵巧":2},hires=4,temporary={"炎":90},
                                  pendingFreeze={"name":"仇白"},free=1,frozen=True,wave="w",coins=0))
        g.phase="transition"
        g.turn["rolls"]=3
        g.issue(dict(op="arrive",revision=0))
        v=dict(round=2,coins=8,life=23,actualDifficulty=20,level=1,layers={"炎":28})
        g.commit(dict(op="arrive",revision=0,verified=True,view=v))
        self.assertFalse({"temporary","wave","pendingFreeze"} & g.data.keys())
        self.assertEqual(g.data["layers"],{"炎":28,"灵巧":2})
        self.assertEqual(g.layer_rounds,{"炎":2,"灵巧":1})
        self.assertEqual(g.turn["rolls"],0)
        self.assertEqual(g.data["hires"],0)
        self.assertFalse(g.data["free"])


class ScoringTests(TestCase):
    def test_choose_from_bp(self):
        d=opening_plan(initial())
        self.assertEqual(d.action["custom"],{"赤刃明霄陈":5})
        self.assertIn("炎灵巧",[v["name"] for v in d.action["routes"]])

    def test_ordinary_buy_without_weights(self):
        g=GameState.start(initial())
        snap=deepcopy(g)
        d=choose(g,double(view(g.data)))
        self.assertEqual(g,snap)
        self.assertEqual(d.action["name"],"拉普兰德")
        self.assertTrue(d.payload["order"]["autoWeights"])
        self.assertEqual({v["op"] for v in d.candidates},{"close","roll","buy","upgrade"})
        self.assertEqual(d.action["net"],d.candidates[0]["net"])

    def test_bad_frame_and_unmatched_confirmation(self):
        g=GameState.start(initial())
        a=view(g.data)
        for b in (None,a,dict(a,level=2),dict(a,coins=5),dict(a,remaining=2),dict(a,frozen=True),
                  dict(a,actualDifficulty=19),dict(a,upgradeCost=3),dict(a,store=a["store"][:2]),
                  view(g.data,["-","云际","风絮","温蒂"])):
            with self.subTest(b=b):
                result=choose(g,(a,b))
                self.assertEqual(result.action["op"],"review")
        bad=deepcopy(a)
        bad["store"][0]["score"]=.4
        self.assertEqual(choose(g,double(bad)).action["op"],"review")

    def test_keep_lock_after_buy(self):
        s=initial(coins=1,roster=[unit()])
        s["pendingFreeze"]=dict(name="拉普兰德",slot=3,store=["盟约之币","-","拉普兰德","艾丝黛尔"])
        g=GameState.start(s)
        v=view(s,s["pendingFreeze"]["store"])
        self.assertEqual(choose(g,double(v)).action["op"],"freeze")
        self.assertEqual(choose(g,double(dict(v,frozen=True))).action["op"],"close")
        self.assertEqual(choose(g,double(view(s))).action["op"],"review")

    def test_skill_and_safety_caps(self):
        s=initial()
        g=GameState.start(s)
        v=double(view(s,protocolSkill="lit"))
        self.assertEqual(choose(g,v).action["op"],"skill")
        g.turn["skills"]=3
        self.assertEqual(choose(g,v).action["op"],"review")
        g.turn["actions"]=80
        self.assertEqual(choose(g,double(view(s))).action["category"],"limit")
        g.turn["actions"]=0
        self.assertEqual(choose(g,double(view(s,remainingSeconds=1))).action["category"],"timeout")

    def test_overlay_and_missing_hidden_boss(self):
        g=GameState.start(initial(round=15,hidden=""))
        self.assertEqual(choose(g,double(view(g.data))).action["category"],"boss")
        for screen in ("bounty","reward","upgradePending","decision"):
            self.assertEqual(choose(g,double(dict(screen=screen))).action["category"],"overlay")


class PortTests(TestCase):
    def test_expired_while_scanning(self):
        from unittest.mock import Mock
        with patch("stronghold.autonomous.game_state.time",return_value=10) as now:
            game=GameState.start(initial(remainingSeconds=8))
            port=Mock()
            def observe(g):
                now.return_value=17
                return double(view(g.data,remainingSeconds=8))
            port.observe.side_effect=observe
            result=Controller(game).tick(port)
            self.assertEqual(result["category"],"timeout")
            port.execute.assert_not_called()
            self.assertIsNone(game.pending)

    def test_preview_and_pause(self):
        from unittest.mock import Mock
        with TemporaryDirectory() as folder:
            g=GameState.start(initial())
            actor=Controller(g,folder)
            port=Mock()
            port.observe.return_value=double(view(g.data))
            result=actor.tick(port,preview=True)
            self.assertEqual(result["status"],"preview")
            port.execute.assert_not_called()
            self.assertFalse(list(Path(folder).iterdir()))
            (Path(folder)/"PAUSE").touch()
            result=actor.run(port)
            self.assertEqual(result["category"],"manual")
            self.assertEqual(port.observe.call_count,1)

    def test_failure_leaves_transaction_pending(self):
        from unittest.mock import Mock
        with TemporaryDirectory() as folder:
            g=GameState.start(initial())
            actor=Controller(g,folder)
            port=Mock()
            port.observe.return_value=double(view(g.data))
            port.execute.side_effect=ValueError("未确认购买")
            self.assertEqual(actor.run(port)["category"],"receipt")
            self.assertEqual(actor.run(port)["status"],"review")
            self.assertEqual(port.execute.call_count,1)
            copy=GameState.restore(Path(folder)/"checkpoint.json")
            self.assertEqual(copy.pending["name"],"拉普兰德")
            self.assertEqual(copy.data["coins"],7)

    def test_full_run_against_scripted_receipts(self):
        # 测试整局控制流和断点。出怪、战果和排阵用预置回执，不代表实战胜率。
        from stronghold.autonomous.decision import Decision
        class Scripted:
            def observe(self,g):
                v=view(g.data,frozen=True)
                if g.phase=="transition":
                    v["round"]+=1
                    v["layers"]={"炎":v["round"]*10}
                return double(v)
            def execute(self,g,d):
                a=d.action["op"]
                if a=="place":
                    return dict(verified=True,state=g.data,formation=d.payload["formation"])
                if a=="ready":
                    return dict(verified=True,screen="battle")
                if a=="watch":
                    n=g.data["round"]
                    return dict(verified=True,view=dict(watchedRound=n,screen="result" if n==15 else "shop",
                                                        outcome="模拟完成",passed=n))
                raise AssertionError(a)
        g=GameState.start(initial(coins=0,roster=[unit(pos=[2,2])]))
        with TemporaryDirectory() as folder, patch("stronghold.autonomous.controller.placement") as plan, \
                patch("stronghold.autonomous.controller.readiness") as ready:
            plan.side_effect=lambda s:Decision(dict(op="place",units=[[1,"拉普兰德",2,2,"右"]]),
                                              payload=dict(formation={"risk":["宽裕"]}))
            ready.side_effect=lambda *a:Decision(dict(op="ready"))
            actor=Controller(g,folder)
            port=Scripted()
            self.assertEqual(actor.run(port,until_round=1)["status"],"roundEnd")
            actor=Controller(GameState.restore(Path(folder)/"checkpoint.json"),folder)
            self.assertEqual(actor.run(port)["status"],"finished")
            self.assertTrue(actor.game.result["won"])
            self.assertEqual(actor.game.data["layers"]["炎"],150)
            self.assertEqual([r["round"] for r in actor.game.past],list(range(1,16)))
            log=(Path(folder)/"decisions.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(log),15*5-1)
            self.assertEqual(json.loads(log[-1])["status"],"finished")
