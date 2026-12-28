"""Pith 备选路线的静态余池模型，不依赖实机录像。"""
from math import comb
import unittest

from stronghold.strategy.pith_search import PITH, TARGET, PHONE, HR, PAGER, example, search


class PithSearch(unittest.TestCase):
    def test_pool_and_phone(self):
        data=search(example())
        self.assertEqual(data["inventoryByTier"],[142,182,249,268,128,70])
        self.assertAlmostEqual(data["chance"],1-comb(1034,5)/comb(1039,5))
        pith=data["carriers"][PITH]
        self.assertEqual(pith["firstBond"],"调和")
        self.assertEqual(pith["gear"][PHONE]["candidates"],{"魔王":5})
        self.assertEqual(pith["gear"][PHONE]["chance"],0)
        self.assertEqual(data["fiveCarriers"][PITH]["gear"][PHONE]["candidates"],{})
        self.assertEqual(data["fiveCarriers"]["斯卡蒂"]["gear"][PHONE]["chance"],0)
        items=data["carriers"]["斯卡蒂"]["gear"]
        self.assertNotIn("斯卡蒂",items[PHONE]["candidates"])
        self.assertAlmostEqual(items[PHONE]["chance"],5/98,places=6)
        self.assertAlmostEqual(items[PHONE]["upgraded"],1-comb(93,2)/comb(98,2),places=6)
        self.assertLess(items[HR]["chance"],items[PAGER]["chance"])
        self.assertGreater(items[HR]["allSlots"],items[PAGER]["chance"])

    def test_budget_and_triple(self):
        data=search(example())
        first,later=data["rows"]
        self.assertEqual(first["fromCurrent"]["direct"],0)
        self.assertAlmostEqual(first["alreadySix"]["direct"],1-(1-data["chance"])**8)
        self.assertAlmostEqual(later["fromCurrent"]["direct"],1-(1-data["chance"])**10)
        self.assertGreater(later["fromCurrent"]["withOneRecruit"],later["fromCurrent"]["direct"])
        chance=1-(comb(939,5)/comb(969,5))**9
        self.assertAlmostEqual(first["stayFive"]["firstTriple"],chance)
        self.assertAlmostEqual(first["stayFive"]["viaTriple"],chance*(1-comb(65,3)/comb(70,3)))
        self.assertAlmostEqual(first["stayFive"]["distinctVariant"],chance*3/14)
        s=example()
        s["roster"]=s["roster"][:-2]
        self.assertEqual(search(s)["rows"][0]["stayFive"]["viaTriple"],0)

    def test_ban_free_miracle_and_held(self):
        s=example()
        ban=search(dict(s,banned=[TARGET]))
        self.assertTrue(ban["banned"])
        self.assertEqual(ban["perTriple"],0)
        self.assertEqual(ban["rows"][0]["alreadySix"]["withOneRecruit"],0)
        s["roster"].append(dict(name=TARGET,elite=True))
        s["free"]=2
        s["level"]=6
        data=search(s,budgets=(4,))
        self.assertEqual(data["remaining"],2)
        self.assertAlmostEqual(data["rows"][0]["alreadySix"]["direct"],1-(1-data["chance"])**2)
        s["bans"].remove("奇迹")
        s.update(layers={"奇迹":100},active={"奇迹":2})
        magic=search(s,budgets=(4,))
        self.assertTrue(magic["guarantee"])
        self.assertAlmostEqual(magic["rebate"],.43)
        self.assertGreater(magic["rows"][0]["alreadySix"]["direct"],1-(1-magic["chance"])**2)
        s["layers"]["奇迹"]=328
        self.assertAlmostEqual(search(s)["rows"][0]["alreadySix"]["direct"],1.)
