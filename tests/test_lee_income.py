"""老鲤的下一次休整收入、三连残值和卖牌损失，全部离线。"""
import unittest

from stronghold.market.lee_income import lee_value, lee_loss
from stronghold.market.sale_value import sale_values, group_loss
from stronghold.strategy.ratings import Ratings
from tests.test_yan_sales import board, SAFE


class LeeIncome(unittest.TestCase):
    def test_first_copy_pays_only_in_future_shops(self):
        values=[lee_value(board(r,bench="")) for r in range(9,16)]
        for r,v in enumerate(values,9):
            self.assertEqual((v["rounds"],v["income"],v["net"]),(15-r,15-r,12-r))
            self.assertAlmostEqual(v["present"],sum(.9**i for i in range(1,16-r)),places=6)
        self.assertTrue(all(a["bonus"]>b["bonus"] for a,b in zip(values,values[1:])))
        self.assertEqual(values[-1]["bonus"],0)
        self.assertEqual(lee_value(board(12,bench=""),price=3)["net"],1)

    def test_duplicate_and_upgrade_conservative_margins(self):
        for held,merge,delta in (("老鲤",False,1),("老鲤 老鲤",True,-1),
                                 ("老鲤*",False,1),("老鲤* 老鲤 老鲤",True,-1)):
            v=lee_value(board(10,bench=held))
            self.assertEqual((v["merge"],v["resaleDelta"],v["net"]),(merge,delta,delta-4))
            self.assertEqual((v["income"],v["present"],v["bonus"]),(0,0,0))

    def test_selling_counts_only_future_income_never_adds_a_hard_lock(self):
        for name,amount in (("老鲤",4),("老鲤*",8)):
            s=board(11,bench=name)
            row=sale_values(Ratings(s,SAFE))["rows"][-1]
            self.assertFalse(row["keep"])
            self.assertIn(f"少收{amount}金","".join(row["why"]))
            last=sale_values(Ratings(dict(s,round=15),SAFE))["rows"][-1]
            self.assertNotIn("少收","".join(last["why"]))
        active=sale_values(Ratings(board(11),SAFE))
        self.assertTrue(active["rows"][-1]["keep"])

    def test_bulk_sale_recomputes_income_instead_of_adding_individual_losses(self):
        for held,single,total in (("老鲤 老鲤",0,4),("老鲤* 老鲤",4,8)):
            s=board(11,bench=held)
            book=sale_values(Ratings(s,SAFE))
            self.assertEqual(lee_loss(11,s["roster"],{4})["income"],single)
            self.assertEqual(lee_loss(11,s["roster"],{5})["income"],0)
            self.assertEqual(lee_loss(11,s["roster"],{4,5})["income"],total)
            selected=book["rows"][-2:]
            loss,lost=group_loss(book,selected)
            self.assertEqual(lost,[])
            expected=lee_loss(11,s["roster"],{4,5})["bonus"]-lee_loss(11,s["roster"],{4})["bonus"]
            self.assertAlmostEqual(loss-sum(a["use"] for a in selected),expected)
