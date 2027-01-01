"""炎灵巧实战中的休整、部署、前排腾格和结算快照。"""
import unittest

from tests.test_market_guards import state, SAFE
from stronghold.strategy.end_turn import formation_plan
from stronghold.strategy.ratings import Ratings, activated, counts
from stronghold.strategy.lineup_value import wind_settlement, pending_hire
from stronghold.strategy.position_guard import stacking_notes
from stronghold.strategy.operator_traits import estimate, REFERENCE
from stronghold.market.yan_trade import suzuran_qiu


def yan_board():
    s=state("空弦 风絮* 仇白* 截云 华法琳 余 铃兰 塞雷娅", map="m04",
            route="炎灵巧", actualDifficulty=20, round=10, level=5, hires=2, life=20,
            types=["飞行","复苏"], layers={"炎":145,"灵巧":93,"聚合":77,"精准":28})
    for u,cell in zip(s["roster"], (21,23,43,22,33,42,32,13)):
        u.update(pos=list(divmod(cell,10)), facing="上" if cell==21 else "右")
    s["active"]=activated(counts(s["roster"]))
    return s


class YanSupport(unittest.TestCase):
    def test_yu_is_never_an_acquire_target(self):
        s=yan_board()
        q=Ratings(s,SAFE)
        fox=next(u for u in q.field if u["name"]=="铃兰")
        self.assertEqual(suzuran_qiu(s),0)
        self.assertEqual(q.hold[id(fox)]["layers"]["gain"],{})
        self.assertIn("铃兰对余的叠层为0",stacking_notes(s,q.field,q.active)[0])
        for elite in (False,True):
            result=estimate("铃兰",elite,q.active,dict(REFERENCE,bursts=12),[{"name":"余","elite":True}])
            self.assertFalse(result["gain"])
            self.assertIsNone(result["link"])

    def test_gold_fox_only_counts_real_acquire_phases_and_cells(self):
        s=yan_board()
        fox=s["roster"][6]
        fox.update(elite=True)
        s["roster"][2]["pos"]=[5,2]
        ctx=dict(REFERENCE,round=10,sourcePos=fox["pos"],sourceFacing=fox["facing"])
        self.assertEqual(suzuran_qiu(s),12)
        self.assertEqual(estimate("铃兰",True,s["active"],ctx,s["roster"])["gain"],{"炎":12,"灵巧":12})
        s["roster"][5]["name"]="仇白"
        self.assertEqual(estimate("铃兰",True,s["active"],ctx,s["roster"])["gain"],{"炎":18,"灵巧":18})
        self.assertFalse(estimate("铃兰",True,s["active"],dict(ctx,round=15),s["roster"])["gain"])
        self.assertEqual(suzuran_qiu(dict(s,round=15)),0)

    def test_front_can_move_without_losing_the_second_support(self):
        s=yan_board()
        r=formation_plan(s,width=1,passes=1)
        a=r["after"]
        self.assertFalse(r["before"]["suzuran"])
        self.assertEqual(a["suzuran"],[dict(uid=7,target=3,nextRest={"炎":12,"灵巧":12})])
        self.assertIn([5,3,7],a["warfarin"])
        self.assertFalse(a["backlineFirst"])
        self.assertFalse(a["unblocked"])
        self.assertEqual(a["windSettlement"]["total"],{"炎":16,"聚合":16})
        self.assertEqual(s["roster"][5]["pos"],[4,2])

    def test_wind_cap_and_actual_copy_direction(self):
        s=yan_board()
        field=s["roster"]
        audit=wind_settlement(field,s["active"],9)
        self.assertEqual(audit["triggers"],8)
        self.assertEqual(audit["base"],{"炎":32,"聚合":32})
        self.assertEqual(audit["copied"],audit["base"])
        self.assertEqual(audit["total"],{"炎":64,"聚合":64})
        field[-1]["facing"]="下"
        self.assertFalse(wind_settlement(field,s["active"],9)["copied"])
        self.assertEqual(wind_settlement(field,{"聚合":2},3)["total"],{"聚合":12})
        self.assertIsNone(wind_settlement(field,s["active"],None)["total"])
        field[1]["pos"]=None
        self.assertFalse(wind_settlement(field,s["active"],6)["total"])

    def test_bench_credit_requires_a_real_available_tile(self):
        s=yan_board()
        wind=s["roster"][1]
        wind.update(pos=None,slot=9)
        s["active"]=activated(counts(s["roster"]))
        self.assertEqual(pending_hire(Ratings(s,SAFE))["pos"],[2,3])
        for u in s["roster"]:
            if u.get("pos"):
                u["fixed"]=True
        q=Ratings(s,SAFE)
        s["avoidTiles"]=list(q.board.grid)
        self.assertIsNone(pending_hire(Ratings(s,SAFE)))
        self.assertFalse(wind_settlement(s["roster"],s["active"],6)["deployed"])
