"""部署恢复。用输入计数、撤回两端和拒发回执证明没有重放整组动作。"""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import time
import unittest
from unittest.mock import Mock, patch

import numpy as np

from stronghold.core.board import Board
from stronghold.live import maa_session as maa
from stronghold.live.auto_place import execute
from stronghold.live.deploy_recovery import DeploymentGuard, bench_probe, check_destination, landing
from stronghold.live.placement import Verified, UnclearLanding, detail_stamp, range_direction


def actor(uid, name, pos=None, slot=None, direction="右", **data):
    u = dict(uid=uid,name=name,elite=False,equipment=[],facing=direction)
    u.update(pos=list(pos)) if pos else u.update(slot=slot)
    u.update(data)
    return u


class GuardTest(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.app=SimpleNamespace(sid="game",before_input=Mock(),work=Path(self.temp.name),reader=Mock())
        self.board=Board("m05")
        self.s=dict(actualDifficulty=20,round=6,life=23,coins=0,map="m05",level=3,
                    roster=[actor(1,"镜匠",(2,1)),actor(2,"余",slot=1)])
        self.guard=DeploymentGuard(self.s,time.monotonic()+60)
        self.m=Verified(self.app,self.board,(20,6,23),guard=self.guard)
        self.frame=np.zeros((720,1152,3),np.uint8)
        self.blank=(self.frame,self.frame)
        self.m.frame=Mock(return_value=self.blank)
        self.m.stable=Mock(return_value=self.blank)
        self.points={(2,1):(494,417),1:(112,574)}
        self.guard.view=Mock(return_value=self.points)
        wait=patch("time.sleep")
        wait.start()
        self.addCleanup(wait.stop)

    def test_worker_never_executes_stale_request_and_manual_pause_is_not_recoverable(self):
        client=Mock(pid=123,version="test")
        client.capture.return_value=self.frame
        client.send.return_value=[1.,2.]
        worker=maa.Session("game", client)
        stamp=maa._stamp(255-self.frame,[112,574])
        def request(n,op):
            return worker.dispatch(dict(op=op,session="game",id=n,action=[112,574],reference=stamp,
                                        issued=time.perf_counter(),placementCheck=True))
        result=request("1","input")
        self.assertTrue(result["refusedBeforeSend"])
        self.assertEqual((result["state"],result["inputs"]),("ready",0))
        self.assertIsNone(request("1","input"))
        request("2","pause")
        again=request("3","input")
        self.assertEqual(again["state"],"paused")
        self.assertNotIn("refusedBeforeSend",again)
        client.send.assert_not_called()

    def test_refusal_retargets_marker_once_after_two_frames(self):
        with patch.object(maa,"placement_input",side_effect=[maa.FrameChanged(),None]) as send:
            self.guard.view.side_effect=[self.points,dict(self.points),{(2,1):(494,417),1:(113,574)}]
            self.m.click(self.frame,(112,574))
            self.assertEqual(self.m.frame.call_count,2)
            self.assertEqual(send.call_count,2)
            self.assertEqual(send.call_args.args[1],[113,574])
            self.assertEqual([evt["event"] for evt in self.guard.events],["refusedBeforeSend","newRequest"])

    def test_session_timeout_and_manual_pause_do_not_retry(self):
        for err in [maa.SessionError("未收到动作回执"),maa.GameClosed("窗口变化")]:
            with patch.object(maa,"placement_input",side_effect=err) as send:
                with self.assertRaises(maa.SessionError):
                    self.m.click(self.frame,(112,574))
                self.assertEqual(send.call_count,1)
                self.m.frame.assert_not_called()
        with patch.object(maa,"placement_input") as send:
            (self.app.work/"solo").mkdir()
            (self.app.work/"solo"/"PAUSE").touch()
            with self.assertRaises(ValueError):
                self.m.drag(self.frame,(112,574),(494,444),615)
            send.assert_not_called()

    def test_recheck_cannot_repeat_twice_or_cross_occupancy_change(self):
        with patch.object(maa,"placement_input",side_effect=maa.FrameChanged()) as send:
            self.guard.view.side_effect=[self.points,{1:(112,574)}]
            with self.assertRaisesRegex(ValueError,"整备区变化"):
                self.m.click(self.frame,(112,574))
            self.assertEqual(send.call_count,1)
            self.guard.view.side_effect=None
            with self.assertRaises(maa.FrameChanged):
                self.m.click(self.frame,(112,574))
            self.assertEqual(send.call_count,3)
            with self.assertRaisesRegex(ValueError,"已两次"):
                self.m.click(self.frame,(112,574))
            self.assertEqual(send.call_count,4)

    def test_no_stale_click_on_skill_or_changed_sprite(self):
        with patch.object(maa,"placement_input",side_effect=maa.FrameChanged()) as send:
            with self.assertRaises(ValueError):
                self.m.click(self.frame,(1073,94))
            img=self.frame.copy()
            img[550:598,88:136,:]=255
            self.m.frame.return_value=(img,img)
            with self.assertRaisesRegex(ValueError,"外观变化"):
                self.m.drag(self.frame,(112,574),(494,444),615)
            self.assertEqual(send.call_count,2)

    def test_lower_tap_only_for_stable_slot_and_never_for_drag(self):
        img=self.frame.copy()
        img[550:562,88:136]=255
        p=(112,574)
        self.assertEqual(bench_probe(self.frame,img,1,p,p),14)
        self.assertIsNone(bench_probe(self.frame,img,(2,1),p,p))
        self.assertIsNone(bench_probe(self.frame,img,1,p,(120,574)))
        self.assertIsNone(bench_probe(self.frame,255-img,1,p,p))
        self.m.frame.side_effect=[self.blank,(img,img)]
        with patch.object(maa,"placement_input",side_effect=[maa.FrameChanged(),None]) as send:
            self.m.click(self.frame,p)
            self.assertEqual(send.call_args.args[1],[112,588])
        self.m.frame.side_effect=[self.blank,(img,img),self.blank,(img,img)]
        with patch.object(maa,"placement_input",side_effect=maa.FrameChanged()) as send:
            with self.assertRaises(ValueError):
                self.m.drag(self.frame,p,(494,444),615)
            self.assertEqual(send.call_count,1)

    def test_changed_round_or_unspent_overlay_cannot_recover(self):
        guard=DeploymentGuard(self.s,time.monotonic()+30)
        with patch("stronghold.live.deploy_recovery.Vision") as vision:
            v=vision.return_value
            v.scan.return_value=dict(self.s,round=7,screen="shopClosed")
            with self.assertRaises(ValueError):
                guard.view(self.m,self.frame)
            v.scan.return_value=dict(self.s,screen="shopClosed")
            v.decision_overlay.return_value="unspent"
            with self.assertRaises(ValueError):
                guard.view(self.m,self.frame)

    def test_stable_only_waits_for_same_round_and_rechecks_full_view(self):
        self.m.observe=Mock(side_effect=[ValueError("动画"),None,ValueError("变回合")])
        with patch("stronghold.live.placement.Vision") as vision, patch("stronghold.live.placement.facing_prompt",return_value=None):
            vision.return_value.header.return_value=dict(round=6,life=23,actualDifficulty=None)
            vision.return_value.decision_overlay.return_value=False
            Verified.stable(self.m)
            self.guard.view.assert_called_once()
            self.assertEqual(self.m.frame.call_count,2)
            vision.return_value.header.return_value.update(round=7)
            with self.assertRaisesRegex(ValueError,"变回合"):
                Verified.stable(self.m)
            self.assertEqual(self.m.frame.call_count,3)

    def test_occupancy_after_receipt_needs_two_consecutive_full_frames(self):
        from stronghold.live.auto_place import occupied
        missing={1:(112,574)}
        loc={1:(2,1),2:1}
        self.guard.view.side_effect=[missing,self.points,missing,self.points,self.points]
        self.m.drag=Mock()
        self.m.click=Mock()
        with patch("stronghold.live.auto_place.check_markers",side_effect=ValueError("遮挡")):
            self.assertEqual(occupied(self.m,loc)[1],self.points)
            self.assertEqual(self.guard.events,[dict(event="markersReread",extra=4)])
            self.guard.view.side_effect=[missing,{**self.points,3:(298,574)}]
            with self.assertRaisesRegex(ValueError,"意外占格"):
                occupied(self.m,loc)
            self.guard.view.side_effect=[missing]*5
            with self.assertRaisesRegex(ValueError,"连续两帧"):
                occupied(self.m,loc)
        self.m.drag.assert_not_called()
        self.m.click.assert_not_called()

    def test_recover_both_sides_never_repeat_swap(self):
        self.guard.attempted=True
        self.m.inspect=Mock()
        self.m.drag=Mock()
        units={u["uid"]:u for u in self.s["roster"]}
        with patch("stronghold.live.placement.face",return_value="右"):
            receipt=self.guard.recover(self.m,{1:(2,1),2:1},2,(2,1),1,units,set(),"右")
            self.assertEqual(receipt["at"],(2,1))
            self.assertEqual([c.args for c in self.m.inspect.call_args_list],[((2,1),"余"),(1,"镜匠")])
            self.m.inspect.side_effect=[(),ValueError("身份不符")]
            with self.assertRaisesRegex(ValueError,"身份不符"):
                self.guard.recover(self.m,{1:(2,1),2:1},2,(2,1),1,units,set(),"右")
        self.m.drag.assert_not_called()

    def test_no_receipt_for_wrong_destination_or_unissued_input(self):
        with self.assertRaisesRegex(ValueError,"缺少"):
            self.guard.recover(self.m,{1:(2,1)},1,1,None,{},set(),None)
        with self.assertRaisesRegex(ValueError,"完整落格"):
            check_destination({1:(2,1)},1,1,None,{(2,1)},set())
        with self.assertRaises(ValueError):
            check_destination({1:(2,1)},1,1,None,{1},{1})
        with self.assertRaises(ValueError):
            landing({1:(2,1),2:3},1,1,2)
        self.assertEqual(landing({1:(2,1),2:3},1,3,2),{1:3,2:(2,1)})

    def test_hidden_up_after_late_marker_needs_selected_name_and_two_clean_frames(self):
        self.m.inspect=Mock()
        self.m.drag=Mock()
        units={1:actor(1,"摆渡人",slot=2)}
        point={(3,3):(576,278)}
        self.guard.attempted=True
        self.guard.view.return_value=point
        def read():
            return self.guard.recover(self.m,{1:2},1,(3,3),None,units,set(),"上")
        with self.assertRaisesRegex(ValueError,"朝向仍有冲突"):
            read()
        self.guard.selected=True
        self.guard.view.side_effect=[point,{},point,point]
        self.assertEqual(read()["facingProof"],"prompt+name+twoFrames")
        self.assertEqual(self.m.stable.call_count,6)
        self.assertEqual(self.m.inspect.call_args.args,((3,3),"摆渡人"))
        self.m.drag.assert_not_called()

    def test_hidden_up_cannot_override_other_arrow_or_unexpected_marker(self):
        self.m.inspect=Mock()
        self.guard.attempted=self.guard.selected=True
        self.guard.view.return_value={(3,3):(576,278)}
        def read():
            return self.guard.recover(self.m,{1:2},1,(3,3),None,{1:actor(1,"摆渡人",slot=2)},set(),"上")
        with patch("stronghold.live.placement.face",side_effect=[None,"右"]):
            with self.assertRaisesRegex(ValueError,"朝向仍有冲突"):
                read()
        self.guard.view.return_value[1]=(112,574)
        with self.assertRaisesRegex(ValueError,"完整落格"):
            read()
        self.m.inspect.assert_called_once()

    def test_field_transfer_cannot_accept_an_arbitrary_heading(self):
        self.m.inspect=Mock()
        self.guard.attempted=True
        self.guard.view.return_value={(3,3):(576,278)}
        def read(previous):
            return self.guard.recover(self.m,{1:(2,1)},1,(3,3),None,{1:actor(1,"摆渡人",(2,1))},
                                      set(),"上",previous_facing=previous)
        with patch("stronghold.live.placement.face",return_value="右"):
            with self.assertRaisesRegex(ValueError,"朝向仍有冲突"):
                read("左")
            self.assertEqual(read("右")["facing"],"右")

    def test_matching_title_digits_only_in_same_modal(self):
        v=Mock()
        v.header.return_value=dict(actualDifficulty=None,round=6,life=23)
        expected=20,6,23
        with patch("stronghold.live.placement.in_detail",return_value=True):
            for header in ("规租等级20","规暖等源20"):
                v.text.side_effect=[(header,.86),("20",.99),("20",.99)]
                self.assertEqual(detail_stamp(v,self.frame,expected),expected)
            for bad in [("19",.99),("20",.78)]:
                v.text.side_effect=[("规租等级20",.88),("20",.99),bad]
                self.assertIsNone(detail_stamp(v,self.frame,expected)[0])
            v.header.return_value.update(actualDifficulty=19)
            self.assertEqual(detail_stamp(v,self.frame,expected)[0],19)
            v.header.return_value.update(actualDifficulty=None,round=7)
            self.assertEqual(detail_stamp(v,self.frame,expected),(None,7,23))

    def test_dismiss_only_identified_same_panel(self):
        self.m.observe=Mock()
        self.m.click=Mock()
        self.app.reader.line.return_value=("源石流发生装置",.997)
        with patch("stronghold.live.placement.in_detail",return_value=True), \
                patch("stronghold.live.placement.facing_prompt",return_value=None):
            self.m.clear_detail(self.frame)
            self.assertEqual(self.m.click.call_args.args[1],(308,153))
            self.m.click.reset_mock()
            self.app.reader.line.side_effect=[("源石流发生装置",.99)]*2+[("余",.99)]*2
            with self.assertRaises(ValueError):
                self.m.clear_detail(self.frame)
            self.m.click.assert_not_called()

    def test_transient_name_rereads_but_conflict_never_dismisses(self):
        self.m.observe=Mock()
        self.m.dismiss=Mock()
        self.m.open_detail=Mock(return_value=self.blank)
        with patch("stronghold.live.placement.in_detail",return_value=True), \
                patch("stronghold.live.placement.Vision.detail_name") as name:
            fail=ValueError("详情姓名无法核实，未学习模板")
            name.side_effect=[fail,"折桠","折桠"]
            self.m.inspect(1,"折桠")
            self.assertEqual(name.call_count,3)
            self.m.dismiss.reset_mock()
            name.side_effect=[fail,"折桠","镜匠"]
            with self.assertRaisesRegex(ValueError,"实际为镜匠"):
                self.m.inspect(1,"折桠")
            self.m.dismiss.assert_not_called()

    def test_orange_tile_is_not_a_direction(self):
        img=self.frame.copy()
        img[335:338,10:275,0]=255
        img[409:468,634:695]=(0,145,255)
        self.assertIsNone(range_direction(img,"星极"))
        y,x=np.indices((52,58))
        img[411:463,635:693,:]=0
        img[411:463,635:693][(x+y)%40<20]=(0,145,255)
        self.assertEqual(range_direction(img,"星极"),"右")
        self.assertIsNone(range_direction(img,"余"))
        img[411:463,459:517]=img[411:463,635:693]
        self.assertIsNone(range_direction(img,"星极"))


class MovementTransaction(unittest.TestCase):
    def setUp(self):
        t=TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.pilot=SimpleNamespace(work=Path(t.name),before_input=Mock(),map_profile={},sid="x")
        self.state=dict(actualDifficulty=20,round=6,life=22,coins=0,map="m05",level=3,
                        roster=[actor(1,"折桠",(2,1)),actor(2,"镜匠",slot=9),
                                actor(3,"角峰",slot=8)])
        self.hint=dict(units=[[2,"镜匠",3,2,"右"],[3,"角峰",3,4,"右"]],risk=["临界","临界"],
                       steps=[dict(op="bench",uid=1,name="折桠",src=(2,1),dest=None),
                              dict(op="deploy",uid=2,name="镜匠",src=None,dest=(3,2)),
                              dict(op="deploy",uid=3,name="角峰",src=None,dest=(3,4))])
        self.pilot.layout_hint=self.hint
        self.m=Mock()
        self.m.withdraw.return_value=dict(verified=True,facing=None,at=1,unit="折桠")
        self.m.range_proof=None
        self.m.move.side_effect=lambda src,dst,name,*a,**kw:dict(verified=True,unit=name,at=dst,facing="右")
        for k,kwargs in [("Verified",dict(return_value=self.m)),("check_view",{}),
                         ("occupied",dict(side_effect=lambda mover,loc:(object(),{p:p for p in loc.values()}))),
                         ("face",dict(return_value="右"))]:
            p=patch("stronghold.live.auto_place."+k,**kwargs)
            setattr(self,k,p.start())
            self.addCleanup(p.stop)

    def deploy(self):
        return execute(self.pilot,self.state,from_shop=True,repair_turns=True)

    def test_withdrawal_is_only_verified_not_repeated(self):
        def uncertain(*args):
            self.m.guard.attempted=True
            raise UnclearLanding("撤回后暂时没认出")
        self.m.withdraw.side_effect=uncertain
        with patch.object(DeploymentGuard,"recover",return_value=self.m.withdraw.return_value) as read:
            result=self.deploy()
        self.assertEqual(result["op"],"placed")
        self.m.withdraw.assert_called_once()
        self.assertEqual([item["uid"]for item in result["progress"]],[1,2,3])
        self.assertEqual([c.args[2]for c in self.m.move.call_args_list],["镜匠","角峰"])
        self.assertEqual(read.call_count,1)

    def test_uncertain_last_move_keeps_both_verified_predecessors(self):
        self.m.move.side_effect=[dict(verified=True,unit="镜匠",at=(3,2),facing="右"),
                                 maa.SessionError("未收到动作回执")]
        with patch.object(DeploymentGuard,"recover") as reread:
            result=self.deploy()
        self.assertEqual(result["op"],"review")
        self.assertEqual([item["uid"]for item in result["progress"]],[1,2])
        self.assertEqual(result["inFlight"]["uid"],3)
        self.assertEqual(self.m.move.call_count,2)
        reread.assert_not_called()
        self.assertFalse((self.pilot.work/"placed_state.json").exists())

    def test_late_occupancy_failure_keeps_the_verified_withdrawal(self):
        self.occupied.side_effect=[(None,{(2,1):1,8:2,9:3}),ValueError("占格不符")]
        result=self.deploy()
        self.assertEqual([r["unit"] for r in result["completed"]],["折桠"])
        self.assertEqual(result["op"],"review")
        self.assertNotIn("inFlight",result)
        self.assertNotIn("uncertain",result)
        self.assertEqual(result["pendingCheck"],dict(uid=1,at=1,other=None))
        self.m.withdraw.assert_called_once()
        self.m.move.assert_not_called()

    def test_terminal_proof_prevents_turning_an_already_oriented_unit(self):
        self.state["roster"]=[actor(1,"褐果",(5,3))]
        self.hint.update(units=[[1,"褐果",5,4,"下"]],
                         steps=[dict(op="move",uid=1,name="褐果",src=(5,3),dest=(5,4)),
                                dict(op="turn",uid=1,name="褐果",dest=(5,4),facing="下")])
        self.m.move.side_effect=None
        self.m.move.return_value=dict(verified=True,unit="褐果",at=(5,4),facing="下",facingProof="detailRange")
        self.assertEqual(self.deploy()["op"],"placed")
        self.m.withdraw.assert_not_called()
        self.m.move.assert_called_once()

    def test_zero_step_hidden_arrow_reopens_detail_without_redeploying(self):
        self.state["roster"]=[actor(1,"摆渡人",(3,3),direction="上")]
        self.hint.update(units=[[1,"摆渡人",3,3,"上"]],steps=[])
        self.face.return_value=None
        self.m.range_proof=((3,3),"摆渡人","上")
        result=self.deploy()
        self.assertEqual(result["op"],"placed")
        self.m.inspect.assert_called_once_with((3,3),"摆渡人")
        self.assertEqual(result["rangeFacing"],[1])
        self.m.withdraw.assert_not_called()
        self.m.move.assert_not_called()
        self.m.range_proof=None
        with patch("stronghold.live.auto_place.occluded_arrow",return_value=True):
            self.assertEqual(self.deploy()["op"],"placed")
            self.assertEqual(self.m.inspect.call_count,1)
        self.pilot.up_receipts={}
        self.assertEqual(self.deploy()["op"],"review")
        self.m.move.assert_not_called()

    def test_contact_equivalence_requires_new_inspection_and_empty_gear(self):
        self.state["roster"]=[actor(1,"余",(3,1))]
        self.hint.update(units=[[1,"余",3,1,"右"]],steps=[])
        self.face.return_value=None
        self.assertEqual(self.deploy()["op"],"placed")
        self.m.inspect.assert_called_once_with((3,1),"余")
        self.state["roster"][0]["equipment"]=["精准狙击镜"]
        self.assertEqual(self.deploy()["op"],"review")
        self.m.move.assert_not_called()

    def test_known_wrong_direction_can_turn_once_but_unproven_never_withdraws(self):
        self.state["roster"]=[actor(1,"摆渡人",(3,3))]
        self.hint.update(units=[[1,"摆渡人",3,3,"上"]],steps=[
            dict(op="turn",uid=1,name="摆渡人",dest=(3,3),facing="上")])
        self.face.return_value=None
        self.assertEqual(self.deploy()["op"],"review")
        self.m.withdraw.assert_not_called()
        self.m.range_proof=((3,3),"摆渡人","右")
        self.m.withdraw.return_value=dict(verified=True,facing=None,at=1,unit="摆渡人")
        self.m.move.side_effect=None
        self.m.move.return_value=dict(verified=True,facing="上",at=(3,3),unit="摆渡人",facingProof="detailRange")
        self.assertEqual(self.deploy()["op"],"placed")
        self.m.withdraw.assert_called_once_with((3,3),1,"摆渡人")
        self.m.move.assert_called_once_with(1,(3,3),"摆渡人","上")

    def test_partial_log_survives_propagated_exception(self):
        from stronghold.autonomous.pilot_port import PilotPort
        from stronghold.autonomous.game_state import GameState
        from tests.test_autonomous import initial
        import json
        game=GameState.start(initial())
        game.pending=dict(op="place")
        choice=SimpleNamespace(action=game.pending,payload={"formation":self.hint})
        self.pilot.records=self.pilot.work
        def fail(pilot,*args,**kw):
            pilot.placement_report={"progress":[dict(uid=2,src=9,dest=[3,2])]}
            raise maa.SessionError("暂停")
        with patch("stronghold.live.auto_place.execute",side_effect=fail):
            with self.assertRaises(maa.SessionError):
                PilotPort(self.pilot).execute(game,choice)
        row=json.loads((self.pilot.records/"solo_placement.jsonl").read_text(encoding="utf8"))
        self.assertEqual((row["progress"][0]["uid"],row["op"]),(2,"review"))

    def test_guard_never_credits_missing_identity_or_wrong_swap(self):
        for fields in ({}, {"unit":"折桠","at":2}, {"unit":"折桠","at":1,"swapped":"角峰"}):
            self.m.withdraw.return_value=dict(verified=True,**fields)
            result=self.deploy()
            self.assertEqual((result["op"],result["progress"]),("review",[]))
            self.assertEqual(result["inFlight"]["uid"],1)
        self.m.move.assert_not_called()

    def test_handoff_shows_checked_prefix_without_committing_it(self):
        import json
        from stronghold.autonomous.controller import Controller
        from stronghold.autonomous.decision import Decision
        from stronghold.autonomous.pilot_port import PilotPort
        from stronghold.autonomous.game_state import GameState
        from tests.test_autonomous import initial
        game=GameState.start(initial(**self.state))
        game.phase="deploy"
        action=dict(op="place",revision=game.revision,round=game.data["round"],units=self.hint["units"])
        choice=Decision(action,payload={"formation":self.hint})
        self.m.move.side_effect=[dict(verified=True,unit="镜匠",at=(3,2),facing="右"),
                                 maa.SessionError("回执丢失")]
        d=self.pilot.work/"solo"
        with patch("stronghold.autonomous.controller.choose",return_value=choice):
            result=Controller(game,d).tick(PilotPort(self.pilot))
        self.assertEqual(result["status"],"review")
        packet=json.loads((d/"handoff.json").read_text(encoding="utf8"))
        self.assertTrue(packet["placement"]["checkOnly"])
        self.assertEqual([p["uid"] for p in packet["placement"]["progress"]],[1,2])
        self.assertEqual(packet["placement"]["inFlight"]["uid"],3)
        self.assertEqual(packet["state"]["roster"][0]["pos"],[2,1])
        self.assertEqual(game.pending["op"],"place")
        self.assertEqual(game.phase,"deploy")
        self.assertFalse((self.pilot.work/"placed_state.json").exists())
