"""替换窗口和 OCR，保留实际命令、评分、交易执行和回执校验。"""
from contextlib import ExitStack
from copy import deepcopy
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from stronghold.autonomous.pilot_port import command, mark_manual
from stronghold.autonomous.game_state import GameState, Conflict
from stronghold.live.pilot import Pilot
from stronghold.live.roll_runner import RollSession
from tests.test_autonomous import initial, view, unit


class PilotStep(TestCase):
    def setUp(self):
        stack=ExitStack()
        self.addCleanup(stack.close)
        pilot=object.__new__(Pilot)
        self.pilot=pilot
        pilot.work=Path(stack.enter_context(TemporaryDirectory()))
        pilot.records=pilot.work/"记录"
        pilot.records.mkdir()
        pilot.reader=Mock()
        pilot.map_profile={"map":"m04"}
        pilot.status=Mock(return_value={"state":"ready","inputs":0})
        pilot.snapshot=Mock()
        pilot.before_input=Mock()
        pilot.foreground=Mock(return_value=True)
        pilot.click=Mock()
        pilot.shop=RollSession(pilot.reader,pilot.click,pilot.foreground,pilot.work,confirm_purchase=lambda *a:True)
        pilot.shop.freeze_state=lambda f:False
        pilot.shop.price=lambda f,d,n:d.get("cost",1)
        pilot.handoff=pilot.auto_state=None
        pilot.gear_review=False
        pilot.sync_after=0
        stack.enter_context(patch("stronghold.live.pilot.emit"))
        stack.enter_context(patch("sys.stdout",new=io.StringIO()))
        stack.enter_context(patch("stronghold.live.pilot.time.sleep"))
        stack.enter_context(patch("stronghold.live.upgrade._price",return_value=5))
        stack.enter_context(patch("stronghold.live.trade_receipt.open_slots",side_effect=lambda f,r:f))
        stack.enter_context(patch("stronghold.live.review_resume.geometry",side_effect=lambda f,s:f))
        stack.enter_context(patch("stronghold.autonomous.pilot_port.geometry",side_effect=lambda f,s:f))
        self.state=pilot.work/"state.json"
        self.seed=initial()
        self.state.write_text(json.dumps(self.seed),encoding="utf8")
        self.checkpoint=pilot.work/"solo"/"checkpoint.json"
        self.v=view(self.seed)
        self.after=view(self.seed,["盟约之币","霜叶","-","艾丝黛尔"],coins=5)

    def test_rejoin_paused_solo_preserves_log_and_requires_continuity(self):
        from stronghold.live.pilot import rejoin_folder
        folder=self.pilot.work.resolve()
        game=GameState.start(self.seed)
        game.pause={"category":"manual","why":"核实"}
        game.save(self.checkpoint)
        (self.pilot.records/"start.jsonl").write_text('[1,"scan"]\n',encoding="utf8")
        (self.pilot.records/"end.jsonl").write_text(
            '[0,"a","open","ready",7,true]\n[2,"b","scan","ready",7,true]\n',encoding="utf8")
        self.assertEqual(rejoin_folder(folder.parent,folder.name,7),folder)
        with self.assertRaises(ValueError):
            rejoin_folder(folder.parent,folder.name,8)
        with self.assertRaises(ValueError):
            rejoin_folder(folder.parent,"..",7)
        game.pause=None
        game.save(self.checkpoint)
        with self.assertRaises(ValueError):
            rejoin_folder(folder.parent,folder.name,7)

    def scans(self,*groups):
        self.pilot.shop.scan=Mock(side_effect=[(set(slots),deepcopy(v))
                                    for count,slots,v in groups for _ in range(count)])

    def test_buy_only_one_and_stop(self):
        self.scans((4,[],self.v),(1,[1],self.after))
        result=command(self.pilot,"solo step")
        self.assertEqual(result["status"],"stepLimit",result)
        self.assertEqual(result["action"]["name"],"拉普兰德")
        self.assertEqual(self.pilot.click.call_count,2)
        self.assertEqual([c.args[2] for c in self.pilot.click.call_args_list],[610,675])
        g=GameState.restore(self.checkpoint)
        self.assertEqual(g.revision,1)
        self.assertIsNone(g.pending)
        self.assertEqual(g.data["roster"][0]["slot"],1)
        self.assertEqual(g.data["coins"],5)
        self.assertEqual(g.turn["buys"],1)
        self.assertEqual(command(self.pilot,"solo status")["balance"],5)

    def test_single_refresh_reopens_decision_with_new_store(self):
        v=view(self.seed,["-"]*4)
        self.scans((4,[],v),(2,[],dict(self.v,coins=6)))
        result=command(self.pilot,"solo step")
        self.assertEqual(result["status"],"stepLimit",result)
        self.assertEqual(result["action"]["op"],"roll")
        self.pilot.click.assert_called_once()
        g=GameState.restore(self.checkpoint)
        self.assertEqual((g.turn["rolls"],g.turn["dry"],g.data["coins"]),(1,1,6))
        self.assertEqual(g.data["store"][2]["name"],"拉普兰德")
        self.scans((2,[],dict(self.v,coins=6)))
        self.assertEqual(command(self.pilot,"solo preview")["action"]["name"],"拉普兰德")
        self.pilot.click.assert_called_once()

    def test_single_freeze_never_unfreezes(self):
        self.seed["coins"]=1
        self.state.write_text(json.dumps(self.seed),encoding="utf8")
        v=view(self.seed,["-","拉普兰德","镜匠","-"])
        self.scans((6,[],v))
        self.pilot.shop.freeze_state=lambda f:bool(self.pilot.click.call_count)
        result=command(self.pilot,"solo step")
        self.assertEqual(result["status"],"stepLimit",result)
        self.assertEqual(result["action"]["op"],"freeze")
        self.pilot.click.assert_called_once()
        g=GameState.restore(self.checkpoint)
        self.assertTrue(g.data["frozen"])
        self.assertEqual(g.phase,"deploy")

    def test_opening_profile_without_roster_is_preview_only(self):
        keys=("map","protocol","types","bans","custom","actualDifficulty")
        self.state.write_text(json.dumps({k:self.seed[k] for k in keys}),encoding="utf8")
        self.scans((4,[],self.v))
        result=command(self.pilot,"solo preview")
        self.assertEqual(result["action"]["op"],"buy",result)
        self.assertFalse(self.checkpoint.exists())
        self.pilot.click.assert_not_called()

    def test_change_before_commit_does_not_click(self):
        self.scans((2,[],self.v),(2,[],dict(self.v,coins=5)))
        result=command(self.pilot,"solo run")
        self.assertEqual(result["status"],"review")
        self.pilot.click.assert_not_called()
        h=GameState.restore(self.checkpoint)
        self.assertEqual(h.data["coins"],7)
        self.assertIsNotNone(h.pending)
        packet=json.loads((self.checkpoint.parent/"handoff.json").read_text(encoding="utf-8-sig"))
        self.assertEqual(packet["pending"],h.pending)
        self.assertEqual(packet["state"]["coins"],7)
        self.assertTrue(packet["candidates"])
        with self.assertRaises(Conflict):
            command(self.pilot,"solo run")

    def test_retry_unstable_read_never_spends(self):
        self.scans((2,[],dict(self.v,issues=["未稳定"])),(2,[],self.v))
        self.assertEqual(command(self.pilot,"solo preview")["action"]["op"],"buy")
        self.pilot.click.assert_not_called()
        self.assertFalse(self.checkpoint.exists())

    def test_uncertain_preclick_scans_again_without_repeating_input(self):
        self.scans((2,[],self.v),(1,[],dict(self.v,coins=None,issues=["费用未确认"])),
                   (3,[],self.v),(1,[1],self.after))
        result=command(self.pilot,"solo step")
        self.assertEqual(result["status"],"stepLimit",result)
        self.assertEqual(self.pilot.click.call_count,2)
        self.assertEqual(self.pilot.shop.scan.call_count,7)
        self.assertEqual(command(self.pilot,"solo status")["balance"],5)

    def test_uncharged_then_retry_only_once(self):
        v=view(self.seed,["-","艾丝黛尔","-","-"])
        self.scans((10,[],v),(2,[],dict(self.v,coins=6)))
        result=command(self.pilot,"solo step")
        self.assertEqual(result["status"],"stepLimit",result)
        self.assertEqual(self.pilot.click.call_count,2)
        self.assertEqual([c.args[1:] for c in self.pilot.click.call_args_list],[(1096,508)]*2)
        state=GameState.restore(self.checkpoint)
        self.assertEqual((state.turn["rolls"],state.turn["dry"],state.data["coins"]),(1,1,6))

    def test_charged_identical_shop_never_retries(self):
        v=view(self.seed,["-","艾丝黛尔","-","-"])
        self.scans((4,[],v),(6,[],dict(v,coins=6)))
        result=command(self.pilot,"solo step")
        self.assertEqual(result["status"],"review",result)
        self.assertEqual(result["action"]["op"],"roll")
        self.pilot.click.assert_called_once()
        self.assertEqual(GameState.restore(self.checkpoint).pending["op"],"roll")

    def test_receipt_rechecks_weak_new_card_before_writing_store(self):
        empty=view(self.seed,["-"]*4)
        receipt=dict(self.v,coins=6)
        weak=deepcopy(receipt)
        weak["store"][1]["score"]=.78
        self.scans((4,[],empty),(2,[],weak),(2,[],receipt))
        result=command(self.pilot,"solo step")
        self.assertEqual(result["status"],"stepLimit",result)
        self.pilot.click.assert_called_once()
        self.assertEqual(self.pilot.shop.scan.call_count,8)
        stored=GameState.restore(self.checkpoint).data
        self.assertEqual(stored["coins"],6)
        self.assertEqual(stored["store"][1]["score"],.99)

    def test_paid_refresh_does_not_repeat_on_conflicting_board(self):
        empty=view(self.seed,["-"]*4)
        self.scans((4,[],empty),(6,[6],dict(self.v,coins=6)))
        result=command(self.pilot,"solo step")
        self.assertEqual(result["status"],"review",result)
        self.pilot.click.assert_called_once()
        self.assertEqual(GameState.restore(self.checkpoint).pending["op"],"roll")

    def test_sold_slot_with_extra_digit_only_rescans(self):
        self.seed["coins"]=3
        self.state.write_text(json.dumps(self.seed),encoding="utf8")
        correct=dict(self.after,coins=1)
        self.scans((4,[],dict(self.v,coins=3)),(1,[1],dict(self.after,coins=10)),
                   (1,[1],dict(self.after,coins=None,issues=["费用未确认"])),(2,[1],correct))
        result=command(self.pilot,"solo step")
        self.assertEqual(result["status"],"stepLimit",result)
        self.assertEqual(self.pilot.click.call_count,2)
        g=GameState.restore(self.checkpoint)
        self.assertEqual((g.data["coins"],g.data["hires"],g.data["roster"][0]["name"]),(1,1,"拉普兰德"))

    def test_legacy_manual_then_sync(self):
        import os
        self.scans((4,[],self.v))
        self.assertEqual(command(self.pilot,"solo sync")["status"],"synced")
        mark_manual(self.pilot)
        self.assertEqual(command(self.pilot,"solo status")["pause"]["category"],"manual")
        os.utime(self.state,ns=(0,self.checkpoint.stat().st_mtime_ns-1))
        with self.assertRaises(Conflict):
            command(self.pilot,"solo sync")
        self.state.write_text(json.dumps({"state":dict(self.seed,coins=5,hires=1,roster=[unit()])}),encoding="utf8")
        os.utime(self.state,ns=(0,self.checkpoint.stat().st_mtime_ns+1000000))
        self.scans((2,[1],self.after))
        answer=command(self.pilot,"solo sync")
        self.assertEqual(answer["balance"],5)
        self.assertIsNone(GameState.restore(self.checkpoint).pause)
        self.pilot.click.assert_not_called()

    def test_status_preview_keep_old_interface(self):
        self.scans((2,[],self.v))
        cache=self.pilot.auto_state={"active":True}
        self.pilot.action("solo status")
        self.pilot.action("solo preview")
        self.assertIs(self.pilot.auto_state,cache)
        self.pilot.click.assert_not_called()

    def test_external_order_has_priority(self):
        (self.pilot.work/"plan.json").write_text("{}",encoding="utf8")
        with self.assertRaises(Conflict):
            command(self.pilot,"solo run")
        self.pilot.click.assert_not_called()
        self.assertTrue((self.pilot.work/"plan.json").exists())

    def test_command_parser_and_ai_handoff(self):
        self.scans((4,[],self.v),(1,[1],self.after))
        self.pilot.run(io.StringIO("solo step\nsolo status\nmanual\nquit\n"))
        self.assertEqual(self.pilot.click.call_count,2)
        self.assertEqual(GameState.restore(self.checkpoint).pause["category"],"manual")
