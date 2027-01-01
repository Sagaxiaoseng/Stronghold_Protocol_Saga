import unittest
from unittest.mock import Mock, patch

from stronghold.live.upgrade import guard_raw, upgrade


class Upgrade(unittest.TestCase):
    def setUp(self):
        self.p = Mock()
        self.p.foreground.return_value = True
        self.p.shop.vision.text.side_effect = lambda frame,box: ("3" if box[1]==557 else "升级", .99)
        cards = [dict(slot=i, name=name, kind="operator", score=.99)
                 for i, name in enumerate(("拜松", "镜匠", "杰克", "地灵"), 1)]
        self.old = dict(screen="shop", round=3, actualDifficulty=20, life=23,
                        remaining=3, level=1, coins=4, store=cards, issues=[])
        self.pending = dict(self.old, screen="upgradePending", upgradeX=430, upgradeTo=2,
                            issues=["尚未确认升级"])
        extra = [dict(slot=1, kind="empty")] + [dict(c, slot=c["slot"]+1) for c in cards]
        self.done = dict(self.old, coins=1, level=2, store=extra)
        ctx = patch("stronghold.live.upgrade.time.sleep")
        ctx.start()
        self.addCleanup(ctx.stop)

    def play(self, frames):
        self.p.shop.click.reset_mock()
        self.p.shop.scan.side_effect = [(object(), obs) for obs in frames]
        return upgrade(self.p, 3, 1, 3)

    def test_missed_preview_and_confirmation_are_separately_bounded(self):
        rec = self.play([self.old]*6 + [self.pending]*8 + [self.done]*2)
        self.assertEqual(rec["clicks"], dict(preview=2, confirm=2))
        self.assertEqual((rec["level"], rec["coins"]), (2, 1))
        self.assertTrue(all(c.args[1:] == (430,668) for c in self.p.shop.click.call_args_list))

    def test_resume_visible_confirm_without_toggling_back(self):
        rec = self.play([self.pending]*2 + [self.done]*2)
        self.assertEqual(rec["clicks"], dict(preview=0, confirm=1))

    def test_free_reward_is_not_the_normal_shop(self):
        self.p.shop.reward_screen.return_value="reward"
        with self.assertRaisesRegex(ValueError,"三选一"):
            self.play([self.old])
        self.p.shop.click.assert_not_called()

    def test_late_debit_or_capacity_change_no_double_spend(self):
        for middle in (dict(self.pending, coins=1), dict(self.done, coins=4)):
            rec = self.play([self.old]*2 + [self.pending]*2 + [middle]*6 + [self.done]*2)
            self.assertTrue(rec["verified"])
            self.assertEqual(self.p.shop.click.call_count, 2)

    def test_reject_changed_price_round_life_preview_or_already_done(self):
        for frame in (self.done, dict(self.old, round=4), dict(self.old, coins=1),
                      dict(self.pending, upgradeTo=3), dict(self.old, screen="bounty")):
            with self.assertRaises(ValueError):
                self.play([frame]*4)
            self.p.shop.click.assert_not_called()
        self.p.shop.vision.text.side_effect = None
        self.p.shop.vision.text.return_value = ("5", .99)
        with self.assertRaises(ValueError):
            self.play([self.old]*2)
        self.p.shop.click.assert_not_called()

    def test_stuck_or_wrong_store_cannot_release_next_purchase(self):
        bad = dict(self.done, store=[*self.done["store"][:-1], dict(slot=5,kind="empty")])
        for frames in ([self.pending]*18, [self.old]*2+[self.pending]*2+[bad]*8,
                       [self.pending]*2+[dict(self.pending,life=22)]):
            with self.assertRaises(ValueError):
                self.play(frames)
            self.assertLessEqual(self.p.shop.click.call_count, 2)

    def test_raw_upgrade_cannot_be_chained_with_purchase(self):
        self.p.shop.vision.scan.return_value = self.old
        with self.assertRaises(ValueError):
            guard_raw(self.p, object(), 424, 622)
        self.p.shop.vision.scan.return_value = dict(self.old, level=4)
        guard_raw(self.p, object(), 410, 622)
        self.p.shop.vision.scan.return_value = self.pending
        with self.assertRaises(ValueError):
            guard_raw(self.p, object(), 424, 670)

    def test_same_width_shop_changed_level_and_wallet_required(self):
        initial = dict(self.done, coins=10)
        pending = dict(initial, screen="upgradePending",upgradeX=299,upgradeTo=3)
        billed = dict(initial, coins=7)
        done = dict(billed, level=3)
        self.p.shop.scan.side_effect = [(object(), obs) for obs in
                                       [initial]*2+[pending]*2+[billed]*2+[done]*2]
        receipt = upgrade(self.p, 3, 2, 3)
        self.assertEqual((receipt["level"],receipt["coins"],self.p.shop.click.call_count),(3,7,2))

    def test_pilot_cancels_later_clicks_on_price_mismatch_and_raw_coordinate(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from stronghold.live.pilot import Pilot
        with TemporaryDirectory() as tmp, patch("builtins.print"):
            pilot = Pilot.__new__(Pilot)
            pilot.records = Path(tmp)
            pilot.status = pilot.before_input = pilot.snapshot = Mock()
            pilot.foreground = Mock(return_value=True)
            pilot.reader, pilot.shop, pilot.click = Mock(), self.p.shop, Mock()
            pilot.shop.scan.return_value=(object(),self.old)
            pilot.shop.vision.scan.return_value=self.old
            pilot.run(["upgrade 3 1 2;944 607;944 675","424 622;944 607;944 675"])
            pilot.click.assert_not_called()
            pilot.shop.click.assert_not_called()
            errors=[c.args[1] for c in pilot.snapshot.call_args_list if len(c.args)>1]
            self.assertIn("费用",errors[0])
            self.assertIn("裸坐标",errors[1])
