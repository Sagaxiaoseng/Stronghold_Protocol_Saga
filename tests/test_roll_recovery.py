"""N20 漏点恢复。模拟双帧和真实截图均在离线模式执行，不连接 Maa 输入会话。"""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import Mock, patch

from stronghold.live.roll_runner import RollSession, center, purchase_button
from stronghold.market.batch import batch_order
from stronghold.paths import LOCAL, MAA_MODELS, MAA_PACKAGES
from tests.test_auto_batch import state, view


def shop(s, cards, **kw):
    obs=view(s,cards,coinSlots=[],**kw)
    for i,row in enumerate(obs["store"],1):
        row["slot"]=i
    return obs


class Recovery(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.tap=Mock()
        self.rs=RollSession(Mock(),self.tap,lambda:True,tmp.name,confirm_purchase=Mock(return_value=True))
        self.rs.vision=Mock()
        self.rs.vision.detail_name.return_value="镜匠"
        self.rs.price=lambda frame,item,count:item["cost"]
        self.rs.freeze_state=lambda frame:False
        for ctx in (patch("stronghold.live.roll_runner.time.sleep"),
                    patch("stronghold.live.trade_receipt.open_slots",side_effect=lambda f,r:f)):
            ctx.start()
            self.addCleanup(ctx.stop)
        self.s=state()
        self.order=batch_order(self.s,dict(weights={"镜匠":100,"野鬃":0,"灰喉":0,"随身身份牌":0},
                                           maxBuys=1,rolls=1,floor=0,autoFreeze=False))
        self.cards=["随身身份牌","镜匠","灰喉","野鬃"]
        self.a=shop(self.s,self.cards)
        self.sel=shop(self.s,self.cards,issues=["商店第 2 格未确认"])
        self.sel["store"][1].update(name=None,raw="确认购买")
        self.b=shop(self.s,["随身身份牌","-","灰喉","野鬃"],coins=2)
        self.old=shop(self.s,["随身身份牌","野鬃","灰喉","野鬃"])
        self.fresh=shop(self.s,["随身身份牌","灰喉","灰喉","野鬃"],coins=3)

    def play(self,frames):
        self.rs.scan=Mock(side_effect=[({4} if o is self.b else set(),o) for o in frames])
        return self.rs.run(self.s,self.order)

    def test_unpaid_refresh_recovered_once_but_counted_as_one_roll(self):
        r=self.play([self.old]*8+[self.fresh]*2)
        self.assertEqual((self.tap.call_count,r["refresh"],r["verifiedRefresh"]),(2,1,1))
        self.assertEqual(r["recoveries"],[dict(action="roll",verified=True)])
        events=[json.loads(v) for v in self.rs.events.read_text(encoding="utf8").splitlines()]
        self.assertEqual([e["stage"] for e in events if "recovery" in e],["retry","receipt"])

    def test_repeat_failure_stops_and_does_not_retry_twice(self):
        r=self.play([self.old]*12)
        self.assertEqual((r["op"],self.tap.call_count,r["verifiedRefresh"]),("review",2,0))
        self.assertEqual(r["recoveries"],[dict(action="roll",verified=False)])

    def test_nonbatch_roll_uses_the_same_live_receipts(self):
        self.order.update(batch=False)
        r=self.play([self.old]*8+[self.fresh]*2)
        self.assertEqual((self.tap.call_count,r["verifiedRefresh"]),(2,1))
        self.assertEqual(r["recoveries"],[dict(action="roll",verified=True)])

    def test_never_retry_free_or_charged_or_contradictory_frames(self):
        for frames,free in [([self.old]*2+[dict(self.old,coins=3)]*4,0),
                            ([self.old]*2+[dict(self.old,coins=3)]+[self.old]*5,0),
                            ([self.old]*8,1),
                            ([self.old]*2+[dict(self.old,level=2)]+[self.old]*5,0),
                            ([self.old]*2+[dict(self.old,screen="bounty")]+[self.old]*5,0)]:
            with self.subTest(free=free,first=frames[2]):
                self.order["free"]=free
                self.tap.reset_mock()
                r=self.play(frames)
                self.assertEqual((self.tap.call_count,r["op"]),(1,"review"))

    def test_recover_first_selection_does_not_create_two_hires(self):
        self.rs.select_purchase=Mock(return_value=None)
        r=self.play([self.a]*4+[self.sel]*2+[self.b])
        self.assertEqual([c.args[2] for c in self.tap.call_args_list],[610,610,675])
        self.assertEqual((r["hires"],r["purchases"]),(1,["镜匠"]))
        self.assertEqual(r["recoveries"],[dict(action="select",verified=True)])

    def test_late_selection_does_not_reclick_the_target(self):
        self.rs.select_purchase=Mock(return_value=None)
        r=self.play([self.a]*2+[self.sel]*2+[self.b])
        self.assertEqual([c.args[2] for c in self.tap.call_args_list],[610,675])
        self.assertTrue(r["verified"])

    def test_empty_slot_before_debit_and_obscured_neighbor_only_rereads(self):
        pending=shop(self.s,["随身身份牌","-","灰喉","野鬃"],coins=self.a["coins"],
                     issues=["商店第 3 格未确认"])
        pending["store"][2].update(name=None,raw="金",score=.29)
        r=self.play([self.a]*2+[pending]*3+[dict(pending,coins=2)]+[self.b]*2)
        self.assertEqual((r["verified"],self.tap.call_count,r["hires"]),(True,2,1))
        self.assertEqual(self.rs.scan.call_count,8)

    def test_empty_slot_with_no_debit_or_balance_rollback_stops(self):
        pending=dict(self.b,coins=self.a["coins"])
        for frames in ([pending]*8, [pending,self.b,pending,self.b,self.b]):
            self.tap.reset_mock()
            r=self.play([self.a]*2+frames)
            self.assertEqual((self.tap.call_count,r["op"]),(2,"review"))

    def test_paid_receipt_with_neighbor_ocr_issue_needs_two_clean_reads(self):
        transient=shop(self.s,["随身身份牌","-","灰喉","野鬃"],coins=2,
                       issues=["商店第 3 格未确认"])
        transient["store"][2].update(name=None,raw="灰喉主提文区",score=.71)
        result=self.play([self.a]*2+[transient]*2+[self.b]*2)
        self.assertTrue(result["verified"])
        self.assertEqual((self.tap.call_count,result["purchases"]),(2,["镜匠"]))
        self.assertEqual(result["hires"],1)

    def test_paid_receipt_stops_if_other_card_changes_or_ocr_persists(self):
        transient=shop(self.s,["随身身份牌","-","灰喉","野鬃"],coins=2,
                       issues=["商店第 3 格未确认"])
        transient["store"][2].update(name=None,score=.71)
        changed=shop(self.s,["随身身份牌","-","忍冬","野鬃"],coins=2)
        for tail in ([self.b,changed], [transient]*4):
            self.tap.reset_mock()
            result=self.play([self.a]*2+[transient]+tail)
            self.assertEqual((self.tap.call_count,result["op"],result["purchases"]),(2,"review",[]))
            self.assertIsNone(self.rs.latest)

    def test_only_confirm_same_card_at_same_slot(self):
        r=self.play([self.a]*2+[self.sel]*2+[self.b])
        self.assertEqual([c.args[1:] for c in self.tap.call_args_list],
                         [(center(4,2),610),(center(4,2),675),(center(4,2),675)])
        self.assertEqual(r["recoveries"],[dict(action="confirm",verified=True)])
        self.assertEqual(r["recruits"]["shopBuys"],1)

    def test_pending_after_selection_retry_or_other_identity_is_not_retried(self):
        self.rs.select_purchase=Mock(side_effect=[None,set(),set()])
        r=self.play([self.a]*4+[self.sel]*4)
        self.assertEqual((self.tap.call_count,r["op"]),(3,"review"))
        self.tap.reset_mock()
        self.rs.vision.detail_name.return_value="灰喉"
        r=self.play([self.a]*2+[self.sel]*2)
        self.assertEqual((self.tap.call_count,r["op"]),(2,"review"))
        self.tap.reset_mock()
        self.rs.vision.detail_name.return_value="镜匠"
        r=self.play([self.a]*2+[dict(self.sel,coins=2),self.sel])
        self.assertEqual((self.tap.call_count,r["op"]),(2,"review"))

    def test_wrong_identity_after_selection_retry_never_gets_confirmation(self):
        self.rs.select_purchase=Mock(return_value=None)
        self.rs.vision.detail_name.return_value="灰喉"
        r=self.play([self.a]*4+[self.sel]*2)
        self.assertEqual(r["op"],"review")
        self.assertEqual([c.args[2] for c in self.tap.call_args_list],[610,610])

    def test_guard_rejects_insufficient_time_foreground_price_lock_or_slots(self):
        self.rs.batch_started=self.rs.action_started=time.perf_counter()
        pair=[(set(),self.a)]*2
        def ready(s=None,observed=pair):
            return self.rs.retry_ready(s or self.s,dict(op="buy",name="镜匠",kind="unit",slot=2,cost=2),
                                       pair,observed)
        self.assertTrue(ready())
        self.assertFalse(ready(dict(self.s,remainingSeconds=1)))
        self.assertFalse(ready(observed=[({2},self.a)]*2))
        self.assertFalse(ready(observed=[(set(),dict(self.a,frozen=True))]*2))
        self.assertFalse(ready(observed=[(set(),dict(self.a,protocolSkill="lit"))]*2))
        self.rs.foreground=lambda:False
        self.assertFalse(ready())
        self.rs.foreground=lambda:True
        self.rs.price=lambda *a:1
        self.assertFalse(ready())


ARCHIVE=LOCAL/"实战接管"/"20261228_032408_e_qj_4pj"/"记录"


@unittest.skipUnless(ARCHIVE.is_dir() and MAA_MODELS.is_dir() and MAA_PACKAGES.is_dir(),
                     "缺少本机离线录像或 Maa OCR 模型")
class ArchivedRecovery(unittest.TestCase):
    def test_real_missed_click_conditions(self):
        from stronghold.live.live import load_image
        from stronghold.live.maa_reader import MaaReader
        with TemporaryDirectory() as folder,MaaReader(live=False) as reader:
            run=RollSession(reader,self.fail,lambda:True,folder,confirm_purchase=purchase_button)
            def image(stamp):
                path=next(ARCHIVE.glob(stamp+"_*.jpg"),None)
                if not path:
                    self.skipTest("对应录像已清理")
                frame=load_image(path)
                return frame,run.vision.scan(frame,shop_only=True)
            for first,last,occupied in [("040251","040259",[9,10]),("041832","041840",[6,7,8,9,10])]:
                pair=[image(first),image(last)]
                s=dict(mode="个人20",roster=[dict(name="镜匠",slot=k) for k in occupied])
                run.batch_started=run.action_started=time.perf_counter()
                self.assertTrue(run.retry_ready(s,dict(op="roll",cost=1),pair,pair))
            for stamp in ("042647","042656"):
                frame,obs=image(stamp)
                self.assertEqual(run.vision.detail_name(frame),"摆渡人")
                self.assertTrue(purchase_button(reader,frame,center(6,6)))
                self.assertEqual(obs["store"][5].get("raw"),"确认购买")
                self.assertEqual((obs["round"],obs["coins"]),(15,11))
