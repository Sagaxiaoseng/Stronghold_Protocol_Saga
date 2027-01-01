"""在内存中送入商店、回执和重算结果，使用真实双帧决策，不接入游戏。"""
import tempfile
import unittest
from unittest.mock import Mock, patch

from stronghold.live.roll_runner import RollSession, center


NAME = "霍尔海雅"
FIT = dict(bodies=2, gain={"精准":16}, value=80, requiresSwap=False, waiting=False)


def view(cash, *cards):
    return dict(screen="shop", round=8, level=4, actualDifficulty=19, life=12,
                coins=cash, remaining=7, store=["-", *cards] + ["-"]*(5-len(cards)))


def play(frames, *, fit=FIT, weight=100, max_buys=2, reserve=0, score=90,
         review=False, merge=False, second_price=3):
    # 初始已持一金。三连用例另持一白，第二笔得到第六张。
    roster=[dict(uid=1, name=NAME, pos=[2,2], facing="右", elite=True)]
    if merge:
        roster.append(dict(uid=2, name=NAME, pos=None, facing="右", elite=False))
    state=dict(frames[0], roster=roster)
    order=dict(round=8, weights={NAME:100}, maxBuys=max_buys, rolls=2,
               reserve=reserve, autoFreeze=False)
    reranked=[]

    def plan(s, o, *, previous=None):
        again=previous is not None
        if again:
            reranked.append(s["coins"])
            o=dict(o, weights={NAME:weight})
        card=dict(kind="unit", name=NAME, cost=3, reason="", model=95,
                  score=score if again else 90, merge=merge and again,
                  stackFit=fit if again else FIT)
        if again and review:
            card["reviewOnly"]="先检查站位"
        filler=dict(kind="unit", name="地灵", cost=2, model=0, score=0, merge=False, reason="")
        return dict(orders=o, table={NAME:card, "地灵":filler}, round=8, life=12,
                    level=4, actualDifficulty=19, coins=s["coins"], free=0,
                    combat={"verdict":"宽裕"}, occupied=1, bench=len(s["roster"])-1,
                    maxBoard=8, vision={"message":""}, pending={}, custom={},
                    closing=False, saleBook={"rows":[]})

    with tempfile.TemporaryDirectory() as folder, \
         patch("stronghold.live.roll_runner.time.sleep"), \
         patch("stronghold.live.roll_runner.prepare", plan), \
         patch("stronghold.market.refresh_choice.before_roll",side_effect=lambda p,s,n,a:a), \
         patch("stronghold.market.roll_policy.prepare", plan):
        clicks=[]
        session=RollSession(Mock(), lambda frame,x,y:clicks.append((x,y)), lambda:True, folder)
        stream=iter(frames)
        session.scan=lambda:(None,next(stream))
        session.price=lambda frame,d,count:second_price if reranked and d["op"]=="buy" else d["cost"]
        result=session.run(state, order)
    return result, clicks, reranked


class RepeatRunner(unittest.TestCase):
    def setUp(self):
        self.first=view(12, NAME, NAME)
        self.sold=view(9, "-", NAME)
        self.start=[self.first,self.first,self.sold,self.sold,self.sold]
        self.end=view(6,"-","-")
        self.one=[(center(6,2),610),(center(6,2),675)]

    def test_confirmed_and_refit_allows_another_slot(self):
        result, clicks, updates=play([*self.start,self.end])
        self.assertEqual(result["purchases"],[NAME,NAME])
        self.assertEqual(updates,[9,6])
        self.assertEqual(clicks,self.one+[(center(6,3),610),(center(6,3),675)])

    def test_same_slot_requires_observed_refresh(self):
        stale=view(9, NAME, NAME)
        result, clicks, _=play([*self.start[:3],stale,stale])
        self.assertEqual(result["op"],"review")
        self.assertEqual(clicks,self.one)
        start=view(12, NAME, "地灵")
        sold=view(9, "-", "地灵")
        fresh=view(8, NAME, "-")
        result, clicks, _=play([start,start,sold,sold,sold,fresh,fresh,view(5)])
        self.assertEqual(result["purchases"],[NAME,NAME])
        self.assertEqual(clicks,self.one+[(1096,508)]+self.one)

    def test_no_repeat_without_realized_gain_and_permission(self):
        cases=[dict(fit=None),dict(fit=dict(FIT,bodies=1)),dict(fit=dict(FIT,value=69)),
               dict(fit=dict(FIT,gain={})),dict(fit=dict(FIT,gain={"精准":0})),
               dict(fit=dict(FIT,waiting=True)),dict(fit=dict(FIT,requiresSwap=True)),
               dict(review=True),dict(score=79),dict(weight=0),dict(second_price=4)]
        for case in cases:
            with self.subTest(**case):
                result, clicks, updates=play(self.start, **case)
                self.assertEqual(result["op"],"review")
                self.assertEqual(result["purchases"],[NAME])
                self.assertEqual(updates,[9])
                self.assertEqual(clicks,self.one)

    def test_receipt_or_repeated_scan_mismatch_stops(self):
        for frames in ([self.first,self.first,view(9, NAME, NAME)],
                       [*self.start[:4],view(9, "-", "地灵")],
                       [*self.start[:2],view(9, "-", "地灵"),self.sold,self.sold]):
            with self.subTest(receipt=frames[2]["store"]):
                result, clicks, _=play(frames)
                self.assertEqual(result["op"],"review")
                self.assertEqual(clicks,self.one)

    def test_max_buys_and_reserved_coins_still_apply(self):
        for case in (dict(max_buys=1),dict(reserve=7)):
            with self.subTest(**case):
                result, clicks, _=play(self.start, **case)
                self.assertEqual(result["purchases"],[NAME])
                self.assertEqual(clicks,self.one)

    def test_merge_finishes_batch_even_if_budget_remains(self):
        result, clicks, updates=play([*self.start,self.end],merge=True,max_buys=4)
        self.assertEqual(result["purchases"],[NAME,NAME])
        self.assertEqual(len(clicks),4)
        self.assertEqual(updates,[9])
