"""周转回执的离线测试。用合成的整备区角标和 OCR 文本，不创建游戏连接。"""
import unittest
from unittest.mock import Mock, patch

import numpy as np

from stronghold.live.trade_receipt import check_detail, new_slot, open_slots, sell_fresh, slots


def bench(occupied, *, opened=False, core=False):
    frame = np.full((720, 1152, 3), 145, np.uint8)
    for slot in occupied:
        if opened:
            x, y = round(135 + 76.25 * (slot - 1)) + 38 * core, 410
        else:
            x, y = 85 + 93 * (slot - 1), 526
        frame[y-10:y+10, x-10:x+10] = 15
        frame[y-6:y+6, x-1:x+1] = 230
    return frame


def labels(**changes):
    # 依次模拟详情的规程、回合、耐久、余额、姓名、按钮、退款。
    values = dict(level="规程等级20", r="12", life="17", gold="3",
                  name="拜松", button="出售", price="+1")
    values.update(changes)
    return [(x,.99) if isinstance(x,str) else x for x in values.values()]


class BenchSlots(unittest.TestCase):
    def test_item_border_on_empty_wood_does_not_count_as_a_unit(self):
        f=bench({9,10},opened=True)
        f[446:486,750:795]=(127,180,223)
        self.assertEqual(open_slots(f,12),{10})
        f[449:480,757:788]=50
        self.assertEqual(open_slots(f,12),{9,10})

    def test_open_camera_shift_and_all_ten_slots(self):
        for occupied in (set(), {1,4,6,10}, set(range(1,11))):
            for core in (False,True):
                frame = bench(occupied,opened=True,core=core)
                self.assertEqual(open_slots(frame,14),occupied if core else set())
                self.assertEqual(open_slots(frame,15 if core else 12),occupied)
                self.assertEqual(open_slots(frame,12 if core else 15),set())

    def test_must_keep_every_old_slot_and_gain_exactly_one(self):
        self.assertEqual(new_slot({3,9},{3,5,9}),5)
        for observed in ({3,9}, {3,6,7,9}, {3,6}):
            with self.assertRaises(ValueError):
                new_slot({3,9},observed)
        for seen in ([None], [True], [0], [11], ["1"], [4,4]):
            with self.assertRaises(ValueError):
                slots({"roster":[dict(slot=i) for i in seen]})


@patch("stronghold.live.trade_receipt.time.sleep")
class FreshSale(unittest.TestCase):
    def setUp(self):
        self.state = dict(round=12,life=17,actualDifficulty=20,coins=5,level=5,
                          roster=[dict(name="余",pos=[5,4]),dict(name="山",slot=3)])
        self.card = dict(name="拜松",kind="unit",cycle=True,merge=False,cost=2,slot=2)
        self.post = dict(round=12,life=17,actualDifficulty=20,coins=3,level=5,
                         remaining=7,coinSlots=[],screen="shop",store="- - 卡达 陨星 余 山".split())
        self.bought = bench({3,9},opened=True)
        self.detail = bench(())
        self.detail[335:338,10:275,0] = 240
        self.checks = [
            (bench({3,9}),dict(self.post,screen="shopClosed")),
            (bench({3}),dict(self.post,screen="shopClosed",coins=4)),
            (bench({3},opened=True),dict(self.post,coins=4)),
            (bench({3},opened=True),dict(self.post,coins=4)),
        ]

    def session(self, *, detail=None, scans=None):
        session = Mock()
        session.scan.side_effect = scans or self.checks
        session.reader.capture.side_effect = [self.detail,self.detail]
        session.reader.line.side_effect = labels() + (detail or labels())
        return session

    def sell(self, session, slot=9, **changes):
        return sell_fresh(session,self.state,dict(self.card,**changes),slot,self.bought,self.post)

    def test_exactly_one_sale_then_reopen_and_check_twice(self, _):
        s = self.session()
        self.assertEqual(self.sell(s),self.checks[-1][1])
        self.assertEqual([c.args[1:] for c in s.click.call_args_list],
                         [(1073,674),(856,574),(575,286),(1073,674)])
        self.assertEqual((s.scan.call_count,s.reader.capture.call_count),(4,2))
        s.log.assert_called_once_with(sold="拜松",slot=9,refund=1,verified=True,post=self.checks[-1][1])

    def test_read_again_on_missing_coins_does_not_repeat_sale(self, _):
        f,obs=self.checks[0]
        transient=(f,dict(obs,coins=None,issues=["费用未确认"]))
        s=self.session(scans=[transient,*self.checks])
        self.assertEqual(self.sell(s),self.checks[-1][1])
        self.assertEqual(s.click.call_count,4)
        s=self.session(scans=[transient]*4)
        with self.assertRaises(ValueError):
            self.sell(s)
        self.assertEqual(s.click.call_count,1)

    def test_no_input_for_old_card_wrong_slot_or_non_cycle(self, _):
        for bad in (dict(name="余"),dict(name="山"),dict(cycle=False),dict(merge=True),
                    dict(kind="gear"),dict(slot=3),dict(slot=8)):
            s = self.session()
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.sell(s,**bad)
            s.click.assert_not_called()

    def test_other_wendy_in_shop_is_not_an_owned_copy(self, _):
        self.state["coins"]=6
        self.post["store"][2]="温蒂"
        records=[(img,dict(obs,coins=6 if i else 3)) for i,(img,obs) in enumerate(self.checks)]
        readings=labels(name="温蒂",price="+3")
        session=self.session(scans=records)
        session.reader.line.side_effect=readings*2
        result=self.sell(session,name="温蒂",cost=3,cycleRefund=3)
        self.assertEqual(result["coins"],6)
        self.assertEqual(session.click.call_count,4)
        self.state["roster"][1]["name"]="温蒂"
        duplicate=self.session(scans=records)
        with self.assertRaises(ValueError):
            self.sell(duplicate,name="温蒂",cost=3,cycleRefund=3)
        duplicate.click.assert_not_called()

    def test_wrong_bench_or_balance_after_closing_stops_before_selecting(self, _):
        for frame,change in ((bench({3,8}),{}), (bench({3,9}),dict(coins=2)),
                             (bench({3,9}),dict(issues=["未核实角标"])),
                             (bench({3,9}),dict(screen="shop"))):
            s = self.session(scans=[(frame,dict(self.checks[0][1],**change))])
            with self.assertRaises(ValueError):
                self.sell(s)
            self.assertEqual(s.click.call_count,1)

    def test_both_details_need_matching_unit_round_price_and_confidence(self, _):
        with self.assertRaises(ValueError):
            check_detail(self.session().reader,bench(()),self.post,"拜松")
        for bad in (dict(name="余"),dict(name=("拜松",.4)),dict(price="+3"),
                    dict(price=("+1",.8)),dict(button="销毁"),dict(gold="4"),
                    dict(r="13"),dict(life="16"),dict(level="规程等级19")):
            s = self.session(detail=labels(**bad))
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.sell(s)
            self.assertEqual(s.click.call_count,2)
            s.log.assert_not_called()

    def test_sale_recheck_never_retries(self, _):
        for index,frame,change in (
            (1,bench({3,9}),{}), (1,None,dict(coins=3)),
            (1,None,dict(issues=["余额不稳"])),
            (2,None,dict(round=13)), (2,None,dict(screen="shopClosed")),
            (3,None,dict(issues=["余额不稳"])), (3,None,dict(level=6)),
            (3,None,dict(remaining=6)), (3,None,dict(coinSlots=[4])),
            (3,None,dict(store="- - 余 陨星 卡达 山".split())),
            (3,bench({4},opened=True),{}), (3,None,dict(coins=5)),
        ):
            scans = self.checks[:]
            base,obs = scans[index]
            scans[index] = (base if frame is None else frame,dict(obs,**change))
            s = self.session(scans=scans)
            with self.subTest(index=index,change=change), self.assertRaises(ValueError):
                self.sell(s)
            self.assertEqual(s.scan.call_count,index+1)
            self.assertEqual(s.click.call_count,3 if index==1 else 4)
            self.assertEqual(sum(c.args[1:]==(575,286) for c in s.click.call_args_list),1)
            s.log.assert_not_called()
