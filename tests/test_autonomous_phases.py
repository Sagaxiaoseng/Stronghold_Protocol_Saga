"""覆盖原局中易误判的三连、调入和转向。所有鼠标动作均为内存回执。"""
import json
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from stronghold.autonomous.controller import choose
from stronghold.autonomous.decision import shop_view
from stronghold.autonomous.game_state import GameState, Conflict
from stronghold.autonomous.pilot_port import load_profile
from stronghold.live.auto_place import execute
from stronghold.live.batch_resume import rebuild_state
from stronghold.live.identity import ambiguous_moves
from stronghold.market.roll_policy import prepare
from tests.test_autonomous import initial, unit, view, double
from tests.test_autonomous_replay import team


def wind_state():
    return initial(round=5,level=3,coins=4,hires=2,upgradeCost=10,previousRoute="炎灵巧",
        layers={"灵巧":21,"叙拉古":18,"精准":8,"迅捷":6},
        roster=team(("拉普兰德",(3,3)),("霜叶*",(2,3)),("陨星",(1,2)),("镜匠",(3,2)),
                    ("乌啾",(1,3)),("卡达",(2,2)),("空弦",(1,1)),("忍冬",10),("风絮",9)))


class PhaseTests(TestCase):
    def test_deploy_before_trading_no_forecast_credit(self):
        s=wind_state()
        shots=double(view(s,["灵巧涡轮手套","波登可","-","-","吉星"]))
        g=GameState.start(shop_view(s,*shots))
        pick=choose(g,shots)
        self.assertEqual(pick.action["op"],"deploySource",pick.action)
        self.assertEqual(pick.action["pos"],[2,1])
        self.assertTrue(pick.context["potential"])
        g.issue(pick.action)
        with self.assertRaises(Conflict):
            g.commit(dict(op="deploySource",revision=0,verified=True,state=g.data))
        after=deepcopy(g.data)
        u=after["roster"][-1]
        u.pop("slot")
        u.update(pos=[2,1])
        g.commit(dict(op="deploySource",revision=0,verified=True,state=after))
        self.assertEqual(g.data["layers"],s["layers"])
        self.assertEqual(g.phase,"shop")
        self.assertEqual((g.data["coins"],g.data["hires"]),(4,2))
        d=choose(g,double(dict(shots[0],remaining=0)))
        self.assertNotEqual(d.action["op"],"deploySource")

    def test_deploy_with_ambiguous_copy_pauses(self):
        s=wind_state()
        s["roster"].append(unit("风絮",10,slot=8,elite=True))
        g=GameState.start(s)
        d=choose(g,double(view(s,["灵巧涡轮手套","波登可","-","-","吉星"])))
        self.assertEqual(d.action["op"],"review")

    def test_promotion_in_round_six(self):
        s=wind_state()
        s.update(round=6,coins=9,hires=0,upgradeCost=9,layers={"灵巧":28,"聚合":7,"精准":8})
        s["roster"][0]["pos"]=[4,3]
        s["roster"][-1]=unit("风絮",9,pos=[3,3])
        s["roster"].append(unit("风絮",10,slot=9))
        cards=["迅捷作战粮","吉星","风絮","伺夜","乌啾"]
        shots=double(view(s,cards))
        g=GameState.start(shop_view(s,*shots))
        pick=choose(g,shots)
        self.assertEqual(pick.action["op"],"buy",pick.action)
        self.assertEqual(pick.action["promotion"]["field"],1)
        g.issue(pick.action)
        p=prepare(g.data,pick.payload["order"])
        post=view(g.data,[*cards[:2],"-",*cards[3:]],coins=6)
        reward=dict(name="仇白",slot=9,before=[10])
        self.assertIsNone(rebuild_state(g.data,p,pick.payload["card"],post,reward=reward))
        state,_=rebuild_state(g.data,p,pick.payload["card"],post,reward=reward,standalone=True)
        receipt=dict(op="buy",revision=0,state=state,verified=True,reward="仇白")
        with self.assertRaises(Conflict):
            g.commit(dict(receipt,reward="镜匠"))
        bad = deepcopy(receipt)
        bad["state"]["layers"]["炎"] = 999
        with self.assertRaisesRegex(Conflict,"永久层数"):
            g.commit(bad)
        bad = deepcopy(receipt)
        bad["state"]["roster"][-1]["name"] = bad["reward"] = "镜匠"
        with self.assertRaisesRegex(Conflict,"奖励等级"):
            g.commit(bad)
        g.commit(receipt)
        self.assertEqual(g.data["hires"],2)
        self.assertEqual(g.max_uid,11)
        self.assertEqual(g.data["roster"][-1]["name"],"仇白")
        self.assertTrue(g.data["roster"][-2]["elite"])

    def test_cant_merge_two_field_units_without_survivor(self):
        s=initial(round=3,coins=3,upgradeCost=3,roster=team(("拉普兰德",(3,3)),("霜叶",(2,2)),
            ("陨星",(1,2)),("镜匠",(3,2)),("霜叶",(2,3))))
        d=choose(GameState.start(s),double(view(s,["盟约之币","霜叶","-","-"])))
        self.assertEqual(d.action["op"],"review",d.action)
        self.assertIn("缺替补",d.action["why"])

    def test_two_field_promotion_needs_same_survivor_in_reward_and_shop(self):
        s=wind_state()
        s.update(round=6,coins=9,hires=0,upgradeCost=9,layers={"灵巧":28,"聚合":7,"精准":8})
        s["roster"][0]["pos"]=[4,3]
        s["roster"][4]=unit("风絮",5,pos=[1,3])
        s["roster"][-1]=unit("风絮",9,pos=[3,3])
        cards=["迅捷作战粮","吉星","风絮","伺夜","乌啾"]
        shots=double(view(s,cards))
        g=GameState.start(shop_view(s,*shots))
        pick=choose(g,shots)
        self.assertEqual(pick.action["promotion"]["field"],2)
        g.issue(pick.action)
        p=prepare(g.data,pick.payload["order"])
        post=view(g.data,[*cards[:2],"-",*cards[3:]],coins=6,remaining=1)
        def rebuild(proof):
            reward=dict(name="仇白",slot=9,before=[10],mergeProof=proof)
            return rebuild_state(g.data,p,pick.payload["card"],post,reward=reward,standalone=True)
        for proof in (None,[9],[5,9],[1,1]):
            self.assertIsNone(rebuild(proof))
        after,_=rebuild([9,9])
        receipt=dict(op="buy",revision=0,state=after,verified=True,reward="仇白")
        with self.assertRaisesRegex(Conflict,"留场"):
            g.commit(dict(receipt,mergeProof=[5,5]))
        g.commit(dict(receipt,mergeProof=[9,9]))
        self.assertEqual([(u["uid"],u["pos"],u["elite"]) for u in g.data["roster"] if u["name"]=="风絮"],
                         [(9,[3,3],True)])
        self.assertEqual(g.data["hires"],2)

    def test_known_copy_review_happens_before_motion(self):
        u=[unit("仇白",1,pos=[2,3],elite=True),unit("仇白",2,slot=4)]
        self.assertEqual(ambiguous_moves(u,[dict(uid=1,op="turn")]),["仇白"])
        self.assertFalse(ambiguous_moves(u,[dict(uid=3,op="move")]))
        self.assertEqual(ambiguous_moves(u,[dict(uid=3,op="swap",other=1)]),["仇白"])

    def test_loaded_checkpoint_never_starts_in_other_window(self):
        with TemporaryDirectory() as folder:
            f=Path(folder)/"checkpoint.json"
            GameState.start(initial()).save(f)
            self.assertEqual(load_profile(f).pause["category"],"manual")
            self.assertIsNone(GameState.restore(f).pause)
        demo=Path(__file__).resolve().parents[1]/"文档"/"纯评分开局示例.json"
        self.assertEqual(load_profile(demo)["map"],"m04")


class VerifiedTurn(TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.app=SimpleNamespace(work=Path(temp.name),before_input=Mock(),map_profile={})
        self.s=initial(round=4,coins=0,roster=[unit(pos=[3,3])])
        goal=[[1,"拉普兰德",3,3,"下"]]
        self.app.layout_hint=dict(units=goal,steps=[dict(uid=1,op="turn",name="拉普兰德",dest=[3,3],facing="下")],
                                  risk=["临界","临界"])
        self.mover=Mock()
        self.mover.withdraw.return_value=dict(verified=True,at=1,unit="拉普兰德")
        self.mover.move.return_value=dict(verified=True,at=(3,3),unit="拉普兰德",facing="下")
        for key,options in (("Verified",dict(return_value=self.mover)),("check_view",{}),
                            ("occupied",dict(side_effect=lambda m,loc:(None,{p:p for p in loc.values()}))),
                            ("face",dict(side_effect=["右","右","下"]))):
            ctx=patch("stronghold.live.auto_place."+key,**options)
            setattr(self,key,ctx.start())
            self.addCleanup(ctx.stop)

    def test_verified_withdraw_and_redeploy(self):
        result=execute(self.app,self.s,from_shop=True,repair_turns=True)
        self.assertEqual(result["op"],"placed",result)
        self.mover.withdraw.assert_called_once_with((3,3),1,"拉普兰德")
        self.mover.move.assert_called_once_with(1,(3,3),"拉普兰德","下")
        self.assertEqual(json.loads((self.app.work/"placed_state.json").read_text(encoding="utf8"))["roster"][0]["facing"],"下")

    def test_no_retry_when_withdraw_uncertain(self):
        self.mover.withdraw.return_value=dict(verified=False)
        result=execute(self.app,self.s,from_shop=True,repair_turns=True)
        self.assertEqual(result["op"],"review")
        self.mover.move.assert_not_called()
        self.assertFalse((self.app.work/"placed_state.json").exists())

    def test_direction_unreadable_or_changed(self):
        for readings in [[None],["右","上"]]:
            self.face.side_effect=readings
            result=execute(self.app,self.s,from_shop=True,repair_turns=True)
            self.assertEqual(result["op"],"review")
            self.mover.withdraw.assert_not_called()
