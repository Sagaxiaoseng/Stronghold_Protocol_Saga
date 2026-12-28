"""炎队投资人从零找起。只用构造的手牌和商店，不读本地战绩。"""
import unittest
from unittest.mock import patch

from stronghold.market.recruit_gear import (PHONE, PAGER, HR, investor_recommend,
                                           recommend, recruit_outcomes)
from stronghold.market.yan_trade import investor_window
from stronghold.strategy.miracle import market
from stronghold.strategy.ratings import Ratings, activated, counts
from tests.test_investor_gear import r11, SAFE


def opening(*held,**changes):
    s=dict(r11(),coins=20,round=9)
    s["roster"]=[u for u in s["roster"] if u["name"] not in ("山","老鲤") or u["name"] in held]
    s["active"]=activated(counts(s["roster"]))
    return Ratings(dict(s,**changes),SAFE)


class Search(unittest.TestCase):
    def test_search_progress_is_not_the_chance_of_hitting_a_single_name(self):
        q=opening("山")
        pager=recommend(q,PAGER,4)
        self.assertEqual(pager["need"],2)
        self.assertEqual(pager["chance"],1.)
        # 一个寻呼模块只选一人，后续要靠普通店再补一位。进阶电话可能当场给两人。
        self.assertLess(pager["value"]["baseline"],pager["value"]["chance"])
        self.assertLess(pager["value"]["chance"],1.)
        phone=recommend(q,PHONE,0,owned=True,upgraded=True)
        self.assertGreater(phone["value"]["chance"],pager["value"]["chance"])
        self.assertLess(phone["value"]["chance"],1.)
        # 没有投资人可当携带者时，跨盟约检索到一名也不等于能组齐。
        start=recommend(opening(),PAGER,4)
        self.assertEqual(start["need"],3)
        self.assertLess(start["score"],pager["score"])

    def test_double_phone_counts_same_name_once(self):
        cards={"锡人":2,"山":1,"老鲤":2}
        seek=["山","锡人","山"]
        self.assertEqual(recruit_outcomes(cards,seek,PHONE),{():.4,("山",):.2,("锡人",):.4})
        # 10 种等可能的两张组合。双锡人仍然只填一个缺口。
        p=recruit_outcomes(cards,seek,PHONE,upgraded=True)
        self.assertEqual(p,{():.1,("山",):.2,("锡人",):.5,("山","锡人"):.2})
        self.assertEqual(recruit_outcomes({"山":1},seek,PHONE,upgraded=True),{():0.,("山",):1.})

    def test_weighted_pager_lists_names_together(self):
        cards={"山":2,"锡人":1,"老鲤":1,"凛御银灰":1}
        p=recruit_outcomes(cards,["山","锡人"],PAGER)
        self.assertAlmostEqual(sum(p.values()),1.)
        self.assertEqual(p[()],0.)
        self.assertAlmostEqual(p[("锡人",)],3/5*2/4*1/3)
        self.assertAlmostEqual(p[("山","锡人")],.6)
        hr=recruit_outcomes(cards,["山","锡人"],HR)
        self.assertEqual(hr,{():.4,("山",):.4,("锡人",):.2})

    @patch("stronghold.market.investor_value.recruit_value")
    def test_zero_held_compares_first_bonds_and_respects_disabled(self,value):
        # 让稀有目标比容易命中的目标收益高，验证按实际边际分选择而非只看池子大小。
        def prefer_lee(window,outcomes,cash,price,**options):
            self.assertEqual((window["need"],cash,price),(3,18,2))
            self.assertAlmostEqual(sum(outcomes.values()),1.)
            score=89 if ("老鲤",) in outcomes else 70
            return dict(score=score,chance=.48,baseline=.25,why="测试收益")
        value.side_effect=prefer_lee
        q=opening(upgradeReserve=2)
        a=recommend(q,PHONE,2)
        self.assertEqual((a["need"],a["bond"],a["seekAny"]),(3,"炎",["老鲤"]))
        self.assertEqual(a["score"],a["value"]["score"])
        self.assertIn("测试收益",a["why"])
        q.noRecruit={"老鲤"}
        b=recommend(q,PHONE,2)
        self.assertEqual((b["carrier"],b["bond"],b["seekAny"]),("华法琳","灵巧",["凛御银灰"]))
        q.noRecruit.add("凛御银灰")
        self.assertIsNone(recommend(q,PHONE,2))

    @patch("stronghold.market.investor_value.recruit_value")
    def test_one_held_passes_complete_distribution_to_value(self,value):
        q=opening("山",banned=["可露希尔"])
        q.noRecruit={"锡人"}
        w=investor_window(q,market(q.s))
        def prefer_investor(window,outcomes,cash,price,**options):
            self.assertEqual(window["need"],2)
            self.assertAlmostEqual(sum(outcomes.values()),1.)
            score=88 if any(len(t)>1 for t in outcomes) else 65
            return dict(score=score,chance=.42,baseline=.2,why="测试收益")
        value.side_effect=prefer_investor
        for g in (PHONE,PAGER):
            a=investor_recommend(q,g,0,w,owned=True,upgraded=g==PHONE)
            self.assertEqual((a["carrier"],a["need"],a["price"]),("山",2,0))
            self.assertEqual(set(a["seekAny"]),{"老鲤","凛御银灰"})
            self.assertEqual(a["recruitAll"],g==PHONE)
            self.assertTrue(any(len(t)==2 for t,p in a["outcomes"]))
            self.assertAlmostEqual(sum(p for t,p in a["outcomes"] if t),a["chance"],places=6)
            self.assertTrue(any(args[0]["recruitAll"]==(g==PHONE) and len(args[1])>2
                                for args,_ in value.call_args_list))
            value.reset_mock()

    def test_missing_two_or_three_needs_room_time_and_permissions(self):
        for held in ((),("山",)):
            q=opening(*held)
            w=investor_window(q,market(q.s))
            self.assertIsNone(investor_recommend(q,PAGER,4,dict(w,slots=w["need"])))
            self.assertIsNone(recommend(opening(*held,round=14),PAGER,4))
            self.assertIsNone(recommend(opening(*held,recruitTargets=[]),PAGER,4))
            self.assertIsNone(recommend(opening(*held,coins=7),PAGER,4))


if __name__=="__main__":
    unittest.main()
