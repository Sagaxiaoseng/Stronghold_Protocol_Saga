"""离线验证四合院的决策和回执。无需游戏进程和个人战绩。"""
import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock, patch

from stronghold.autonomous.closing_equipment import confirm
from stronghold.autonomous.controller import coverage_gaps, _choose
from stronghold.autonomous.game_state import Conflict
from stronghold.live.auto_place import ShopStillOpen, check_view
from stronghold.live.live_vision import Vision
from stronghold.live.roll_runner import RollSession
from stronghold.market.closing_shop import equipment_step
from stronghold.market.market_guards import investment
from stronghold.strategy.courtyard import ORB
from stronghold.strategy.end_turn import courtyard_relay
from stronghold.strategy.operator_traits import amiya_extra, extra_bond
from tests.test_courtyard_strategy import SAFE, Ratings, engine
from tests.test_courtyard_closing import equip_proof


def shop():
    state=engine(round=2, level=1, types=["飞行"], autoScout=True,
                 shop=["镜匠","卡达","灰喉","镜匠"])
    state["store"][0].update(kind="equipment",name="虹彩活血饮料")
    for card in state["store"]:
        card["score"]=1.
    state.update(screen="shop",issues=[],remaining=2)
    return state


class Recon(unittest.TestCase):
    def test_early_scout(self):
        s=shop()
        g=SimpleNamespace(data=s,phase="shop",pause=None,pending=None)
        self.assertEqual(_choose(g,[s,deepcopy(s)]).action["op"],"scout")

    def test_uncovered_flight_even_with_ground(self):
        s=dict(round=2,life=23)
        paths=[dict(shooters=[2]),dict(shooters=[])]
        f=dict(laneSupport=dict(ground={"observed":True},flightPaths=paths))
        self.assertTrue(coverage_gaps(s,f))
        paths[1]["shooters"].append(2)
        self.assertFalse(coverage_gaps(s,f))

    def test_short_name_and_conflict(self):
        import numpy as np
        im=np.full((720,1152,3),255,dtype=np.uint8)
        v=Vision(None)
        values={(11,214,161,241):("空弓",.53),(160,301,220,328):("精准",.99),
                (211,301,275,328):("远见",.99)}
        v.text=lambda im,b:values.get(b,("空弦",.99))
        self.assertEqual(v.detail_name(im),"空弦")
        values[211,301,275,328]=("灵巧",1)
        with self.assertRaises(ValueError):
            v.detail_name(im)
        values[11,214,161,241]=("阿米娅",.98)
        with self.assertRaises(ValueError):
            v.detail_name(im)
        v.text=lambda im,b:("阿米娅",.99)
        self.assertEqual(v.detail_name(im),"阿米娅（医疗）")

    def test_close_requires_four_unchanged_frames(self):
        s=shop()
        pilot=Mock()
        pilot.shop.freeze_state.return_value=False
        pilot.shop.scan.return_value=(None,s)
        with patch("stronghold.live.auto_place.open_slots",return_value=set()), patch("time.sleep"):
            with self.assertRaises(ShopStillOpen):
                check_view(pilot,s,False)
            self.assertEqual(pilot.shop.scan.call_count,4)
            pilot.shop.scan.return_value=(None,dict(s,coins=s["coins"]-1))
            with self.assertRaisesRegex(ValueError,"费用"):
                check_view(pilot,s,False)

    def test_free_retry_requires_unspent_badge(self):
        import time
        s=shop()
        s.update(free=1,mode="个人20")
        r=RollSession.__new__(RollSession)
        r.foreground=lambda:True
        r.confirm_purchase=lambda:True
        r.action_started=r.batch_started=time.perf_counter()
        r.refresh_quote=lambda f:(0,1)
        r.price=lambda *a:0
        original=[(1,s),(2,s)]
        def ok(last):
            return r.retry_ready(s,dict(op="roll",cost=0),original,[(3,s),(4,last)])
        with patch("stronghold.live.trade_receipt.open_slots",return_value=set()):
            self.assertTrue(ok(s))
            self.assertFalse(ok(dict(s,coins=1)))
            r.refresh_quote=lambda f:(0,1) if f!=3 else (1,0)
            self.assertFalse(ok(s))


class Courtyard(unittest.TestCase):
    def test_investor_progress_and_reserve(self):
        scores=[]
        for team,card in [("","锡人"),("山","锡人"),("山 锡人","老鲤")]:
            s=engine("阿米娅（医疗） "+team, round=11,level=5,coins=15)
            row=Ratings(s,SAFE).next_copy(card)
            self.assertTrue(row["courtyard"]["reserve"])
            self.assertTrue(row["investor"]["staging"])
            scores.append(row["courtyard"]["priority"])
        self.assertTrue(scores[0]<scores[1]<scores[2])
        s=engine("阿米娅（医疗）",round=11,level=4,coins=12,upgradeCost=7)
        self.assertTrue(Ratings(s,SAFE).next_copy("锡人")["investor"]["nextLevel"])
        s["coins"]=8
        self.assertFalse(Ratings(s,SAFE).next_copy("锡人")["investor"]["affordable"])
        s["coins"]=12
        s["life"]=2
        self.assertFalse(Ratings(s,SAFE).next_copy("锡人").get("investor"))

    def test_no_prepaid_orb(self):
        for extra,n in (("山 锡人 山",1),("山 锡人 老鲤",2)):
            s=engine(extra,round=12)
            self.assertEqual(investment(s)["orbs"],n)

    def test_amiya_only_counts_actual_hammer_events(self):
        pepe=dict(name="佩佩",elite=True)
        self.assertEqual(amiya_extra(pepe,2,9,ctx={"stuns":0}),0)
        self.assertEqual(amiya_extra(pepe,2,1,ctx={"stuns":4}),8)
        self.assertEqual(amiya_extra(pepe,1,3,ctx={"stuns":20}),9)

    def test_chain_uses_legal_cells_and_pins(self):
        pts=[(2,1),(1,1),(2,2),(3,1),(3,2),(4,1)]
        start={i:(p,"右") for i,p in enumerate(pts)}
        legal={i:{p} for i,p in enumerate(pts)}
        def solve(fixed):
            return list(courtyard_relay(start,start,[0],{1,2},{3,4},{5},
                        {1:1,2:2,3:1,4:1,5:1},legal,fixed))
        result=solve(set())[0]
        self.assertEqual([result[i][1] for i in range(6)],["右","右","下","左","下","右"])
        self.assertFalse(solve({3}))

    def test_last_turn_confirmed_orb(self):
        s=engine(round=15,inventory=[ORB],worn=["奥术法阵"])
        self.assertIsNone(equipment_step(s,{}))
        s["active"]["奥术"]=2
        self.assertEqual(equipment_step(s,{})["item"],ORB)
        s["transferTargets"]={}
        self.assertIsNone(equipment_step(s,{}))

    def test_transfer_each_verified_step(self):
        s=engine(inventory=["灵巧涡轮手套",ORB])
        target=s["roster"][0]
        target["equipment"]=[]
        goal=dict(ready=True,action="可直接装备",bond="灵巧",uid=target["uid"],material="灵巧涡轮手套")
        f=dict(courtyard=dict(transfer=goal))
        self.assertIsNone(equipment_step(dict(s,inventory=[ORB,ORB,goal["material"]]),f))
        for i,item in enumerate((ORB,goal["material"])):
            a=equipment_step(s,f)
            self.assertEqual(a["item"],item)
            a["revision"]=i
            receipt=equip_proof(s,a,f)
            wrong=deepcopy(receipt)
            wrong["equipmentProof"]["uid"]=-1
            with self.assertRaises(Conflict):
                confirm(s,a,wrong,f)
            s=confirm(s,a,receipt,f)
            self.assertEqual(extra_bond(s["roster"][0]),"灵巧" if i else None)
        self.assertFalse(s["inventory"])
        self.assertIsNone(equipment_step(s,f))
