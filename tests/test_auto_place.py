import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import Mock, patch

from stronghold.core.planner import from_state
from stronghold.live.auto_place import execute,validate
from stronghold.live.placement import Verified
from stronghold.live.pilot import Pilot


class AutoPlace(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.pilot=SimpleNamespace(work=Path(self.tmp.name),before_input=Mock(),map_profile={})
        self.s=dict(actualDifficulty=20,round=6,life=20,coins=2,map="m05",level=3,
                    roster=[dict(uid=1,name="镜匠",pos=[4,3],facing="右",elite=False),
                            dict(uid=2,name="余",pos=None,slot=4,facing="右",elite=False)])
        self.hint=dict(units=[[2,"余",2,1,"右"]],risk=["临界","临界"],steps=[
            dict(op="bench",uid=1,name="镜匠",src=(4,3),dest=None),
            dict(op="deploy",uid=2,name="余",src=None,dest=(2,1),facing="右")])
        self.mover=Mock()
        self.mover.withdraw.return_value=dict(verified=True,facing=None)
        self.mover.move.return_value=dict(verified=True,facing="右")
        def occupied(mover,loc):
            return None,{p:p for p in loc.values()}
        for target,values in (("Verified",dict(return_value=self.mover)),("closing",dict(return_value=self.hint)),
                              ("check_view",{}),("occupied",dict(side_effect=occupied)),("face",dict(return_value="右"))):
            ctx=patch("stronghold.live.auto_place."+target,**values)
            setattr(self,target,ctx.start())
            self.addCleanup(ctx.stop)

    def test_withdraw_then_deploy_and_save_only_when_verified(self):
        r=execute(self.pilot,self.s,from_shop=True)
        self.mover.click.assert_called_once()
        self.mover.withdraw.assert_called_once_with((4,3),1,"镜匠")
        self.mover.move.assert_called_once_with(4,(2,1),"余","右",None,previous_facing="右")
        self.assertEqual(r["op"],"placed")
        state=json.loads((self.pilot.work/r["checkpoint"]).read_text(encoding="utf8"))
        self.assertEqual((state["roster"][0]["slot"],state["roster"][1]["pos"]),(1,[2,1]))
        self.assertFalse((self.pilot.work/"state.json").exists())

    def test_replacement_tracks_old_unit_at_the_new_bench_slot(self):
        self.hint.update(units=[[2,"余",4,3,"右"],[1,"镜匠",2,1,"右"]],steps=[
            dict(op="replace",uid=2,name="余",src=None,dest=(4,3),other=1,otherName="镜匠"),
            dict(op="deploy",uid=1,name="镜匠",src=None,dest=(2,1))])
        r=execute(self.pilot,self.s)
        self.assertEqual(r["op"],"placed")
        self.assertEqual(self.mover.move.call_args_list[1].args[:3],(4,(2,1),"镜匠"))

    def test_uncertain_stop_no_second_move(self):
        self.mover.withdraw.side_effect=ValueError("未确认落点")
        r=execute(self.pilot,self.s)
        self.assertEqual((r["op"],r["completed"]),("review",[]))
        self.mover.withdraw.assert_called_once()
        self.mover.move.assert_not_called()

    def test_turn_unknown_or_duplicates_need_review(self):
        self.face.return_value=None
        r=execute(self.pilot,self.s)
        self.assertEqual(r["turns"],[["余",2,1,None,"右"]])
        self.assertFalse((self.pilot.work/"placed_state.json").exists())
        self.s["roster"].append(dict(uid=3,name="镜匠",slot=5,elite=True))
        self.mover.reset_mock()
        self.assertEqual(execute(self.pilot,self.s)["op"],"review")
        self.mover.withdraw.assert_not_called()

    def test_hidden_contact_direction_needs_named_landing_and_no_gear(self):
        self.face.return_value=None
        receipt=dict(verified=True,unit="余",at=(2,1),facing="右")
        self.mover.move.return_value=receipt
        result=execute(self.pilot,self.s)
        self.assertEqual((result["op"],result["equivalentFacing"]),("placed",[2]))
        for change in (dict(unit="镜匠"),dict(at=(3,1))):
            self.mover.move.return_value=dict(receipt,**change)
            self.assertEqual(execute(self.pilot,self.s)["op"],"review")
        self.s["roster"][1]["equipment"]=["精准狙击镜"]
        self.mover.move.return_value=receipt
        self.assertEqual(execute(self.pilot,self.s)["op"],"review")

    def test_identical_plain_copy_can_move_from_verified_source(self):
        self.s["roster"].append(dict(uid=3,name="镜匠",slot=5,elite=False,equipment=[]))
        self.assertEqual(execute(self.pilot,self.s)["op"],"placed")
        self.mover.withdraw.assert_called_once_with((4,3),1,"镜匠")
        self.mover.reset_mock()
        self.s["roster"][2]["equipment"]=["精准狙击镜"]
        self.assertEqual(execute(self.pilot,self.s)["op"],"review")
        self.mover.withdraw.assert_not_called()

    def test_risk_and_stale_state_do_not_move(self):
        self.hint["risk"][-1]="高危"
        self.assertEqual(execute(self.pilot,self.s,from_shop=True)["op"],"review")
        self.mover.click.assert_not_called()
        for s in [dict(self.s,uncertain=True),dict(self.s,round=15,boss="boss_2"),
                  dict(self.s,round=14,boss="boss_15"),dict(self.s,round=15,boss="boss_15",hidden="boss_8")]:
            with self.assertRaises(ValueError):
                validate(s,{})
        with self.assertRaises(ValueError):
            validate(self.s,{"map":"m04"})

    def test_hidden_can_be_read_from_legacy_current_boss(self):
        s=dict(self.s,round=15,boss="boss_15")
        self.assertEqual(from_state(s).leaders,{15:"boss_15"})
        self.assertEqual(from_state(dict(s,boss="boss_2",hidden="boss_15")).leaders,
                         {14:"boss_2",15:"boss_15"})
        self.assertTrue(validate(s,{}))
        self.assertNotIn("hidden",s)

    def test_withdraw_occupied_destination_is_rejected(self):
        m=Verified(Mock(),SimpleNamespace(grid={(4,3):"."}))
        m.inspect=Mock()
        m.drag=Mock()
        m.stable=Mock(return_value=(None,None))
        with patch("stronghold.live.placement.marker",return_value=(10,10)):
            with self.assertRaises(ValueError):
                m.withdraw((4,3),2,"镜匠")
        m.drag.assert_not_called()

    def test_watch_entry_read_only_and_bounded(self):
        with patch("stronghold.live.watch.watch") as w,patch("stronghold.live.pilot.emit"):
            Pilot.action(self.pilot,"watch 9 120")
            w.assert_called_once_with(self.pilot,9,120)
            with self.assertRaises(ValueError):
                Pilot.action(self.pilot,"watch 10 301")
            self.pilot.before_input.assert_not_called()
