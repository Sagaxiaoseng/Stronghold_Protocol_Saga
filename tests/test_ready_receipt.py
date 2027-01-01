"""准备和观战分别使用模拟按钮回执和时钟，不连接游戏。"""
from unittest import TestCase
from unittest.mock import Mock,patch
from types import SimpleNamespace
from stronghold.live.ready import ready
from stronghold.live.watch import watch
from stronghold.live.pilot import Pilot


class ReadyReceipt(TestCase):
    def setUp(self):
        self.now=0.
        self.frame=object()
        self.shop=dict(screen="shop",round=11,actualDifficulty=20,coins=0,life=12,level=5,remaining=0,store=["余"])
        self.started=dict(screen="battle",round=11)
        self.p=SimpleNamespace(reader=Mock(),click=Mock(),foreground=Mock(return_value=True),
                               before_input=Mock(),shop=Mock())
        for name,opts in [("time",dict(monotonic=Mock(side_effect=lambda:self.now),sleep=self.advance,
                                       time=Mock(side_effect=lambda:self.now))),
                          ("preflight",{}),("_key",dict(side_effect=self.key))]:
            p=patch("stronghold.live.ready."+name,**opts)
            self.addCleanup(p.stop)
            setattr(self,name,p.start())

    def advance(self,dt):
        self.now+=dt

    @staticmethod
    def key(pilot,frame,obs,r):
        if obs.get("screen")=="shop" and obs.get("round")==r and obs.get("coins")==0:
            return tuple(obs[k] for k in ("round","level","coins","life"))+(None,None,None,["余"])

    def feed(self,fn):
        self.p.shop.scan.side_effect=lambda:(self.frame,fn())

    def test_retry_first_missed(self):
        self.feed(lambda:self.started if self.p.click.call_count==2 else self.shop)
        rec=ready(self.p,11)
        self.assertTrue(rec["recovered"])
        self.assertEqual(rec["screen"],"battle")
        self.assertLess(self.now,6)
        self.assertEqual(self.p.click.call_count,2)

    def test_twice_missed_never_starts_long_watch(self):
        self.feed(lambda:self.shop)
        with patch("stronghold.live.watch.watch") as w, patch("stronghold.live.pilot.emit"):
            Pilot.action(self.p,"fight 11")
        w.assert_not_called()
        self.assertEqual(self.p.click.call_count,2)
        self.assertLess(self.now,9)

    def test_unspent_and_next_screen_never_repeated(self):
        for screen in ("unspent","secretShop","decision"):
            self.p.click.reset_mock()
            self.feed(lambda:dict(screen=screen) if self.p.click.called else self.shop)
            self.assertEqual(ready(self.p,11)["screen"],screen)
            self.p.click.assert_called_once()
        self.p.click.reset_mock()
        self.feed(lambda:dict(self.shop,coins=4))
        self.assertEqual(ready(self.p,11)["screen"],"funds")
        self.p.click.assert_not_called()

    def test_late_and_uncertain_transitions(self):
        for after,expected in [(dict(self.shop,life=11),"review"),(dict(self.shop,issues=["遮挡"]),"review"),
                               (dict(self.shop,round=12),"shop"),(self.started,"battle")]:
            self.p.click.reset_mock()
            self.now=0
            self.feed(lambda:after if self.now>2.2 else self.shop)
            self.assertEqual(ready(self.p,11)["screen"],expected)
            self.p.click.assert_called_once()

    def test_fading_rest_is_observed_without_retry(self):
        def observation():
            if 0.4 < self.now < 1.3:
                return dict(self.shop,level=4)
            return self.started if self.now>4.0 else self.shop
        self.feed(observation)
        self.assertEqual(ready(self.p,11)["screen"],"battle")
        self.p.click.assert_called_once()

    def test_connection_and_foreground_guards(self):
        self.feed(lambda:self.shop)
        self.p.foreground.side_effect=lambda: not self.p.click.called
        self.assertEqual(ready(self.p,11)["screen"],"review")
        self.p.click.assert_called_once()

    def test_battle_handoff_waits_only_after_verified_battle(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as root:
            self.p.records=Path(root)
            self.feed(lambda:self.started if self.p.click.called else self.shop)
            with patch("stronghold.live.watch.watch",return_value=dict(screen="shop")) as w,patch("stronghold.live.pilot.emit"):
                Pilot.action(self.p,"ready-reviewed 11 watch")
            w.assert_called_once_with(self.p,11,entered=True)
            self.assertTrue((self.p.records/"watch.jsonl").exists())
            self.assertTrue((self.p.records/"ready.jsonl").exists())

    def test_hidden_transition_extends_only_observation(self):
        self.shop["round"]=15
        self.feed(lambda: self.shop if not self.p.click.called else
                  dict(screen="battle",round=15) if self.now>6 else dict(screen="fade"))
        rec=ready(self.p,15)
        self.assertEqual(rec["screen"],"battle")
        self.p.click.assert_called_once()
        self.assertLess(self.now,9)

    def test_hidden_resume_only_once_and_without_intervening_input(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        self.shop["round"]=15
        self.p.status=Mock(return_value={"inputs":72})
        self.feed(lambda: self.shop if not self.p.click.called else dict(screen="fade"))
        with (TemporaryDirectory() as root, patch("stronghold.live.pilot.emit"),
              patch("stronghold.live.watch.watch",return_value=dict(screen="result",watchedRound=15))):
            self.p.records=Path(root)
            Pilot.action(self.p,"ready-reviewed 15 watch")
            self.p.click.assert_called_once()
            receipt=self.p.pending_watch
            self.assertEqual(receipt[0],15)
            for _ in range(2):
                Pilot.action(self.p,"watch 15 160")
            self.p.pending_watch=receipt
            self.p.status.return_value={"inputs":73}
            Pilot.action(self.p,"watch 15 160")
            self.assertEqual(len((self.p.records/"watch.jsonl").read_text("utf8").splitlines()),1)

    def test_incomplete_unknown_does_not_block_ninety_seconds(self):
        self.feed(lambda:dict(actualDifficulty=20,round=11,issues=["未识别"]))
        with patch("stronghold.live.watch.time",self.time):
            rec=watch(self.p,11,90)
        self.assertEqual(rec["screen"],"review")
        self.assertLessEqual(self.now,9)
        self.p.click.assert_not_called()
