import unittest

from stronghold.core.board import Board
from stronghold.core.routes import contacts
from stronghold.market.refresh_choice import bench_pair
from stronghold.strategy.position_guard import rear_cells,rear_guard


class Confluence(unittest.TestCase):
    def test_bench_placeholder_direction_only_applies_to_undeployed_units(self):
        from stronghold.strategy.end_turn import formation_plan
        from tests.test_market_guards import state
        s=state("镜匠",map="m04",actualDifficulty=20,level=1,round=1,life=23)
        u=s["roster"][0]
        u.update(pos=None,slot=10,facing="0")
        result=formation_plan(s,width=1,passes=1)
        self.assertIn(result["units"][0][4],("右","左","上","下"))
        self.assertEqual(u["facing"],"0")
        u.update(pos=[7,1],slot=None)
        with self.assertRaisesRegex(ValueError,"朝向"):
            formation_plan(s,width=1,passes=1)

    def test_all_shortest_routes_exclude_walls_and_first_blocker(self):
        board=Board("m04")
        tail=rear_cells(dict(round=11),board,board.paths)
        self.assertEqual(tail,((1,1),(2,1),(2,2)))
        field={(1,3):1,(1,2):2,(5,3):3,(5,2):4}
        first=contacts(board.paths,field,{1,2,3,4},{1,3,4})
        self.assertIsNone(rear_guard(tail,field,first,{1,3,4}))
        field[(2,1)]=field.pop((1,3))
        self.assertEqual(rear_guard(tail,field,first,{1,3,4}),(2,1))
        self.assertIsNone(rear_guard(tail,field,first,{3,4}))
        self.assertIsNone(rear_guard(tail,field,{"上":(1,None,True,9)},{1,3,4}))
        self.assertFalse(rear_cells(dict(round=11),board,["上"]))
        self.assertFalse(rear_cells(dict(round=14),board,board.paths))

    def test_only_costly_marginal_bench_pairs_are_filtered(self):
        plan=dict(occupied=8,maxBoard=8,orders=dict(batch=True,autoEconomy=True,low=63,high=76))
        lineup=dict(ownedCopies=1,role="过渡",triple=dict(score=1))
        card=dict(kind="unit",cost=3,score=56.8,model=66,lineup=lineup)
        self.assertTrue(bench_pair(plan,"水灯心",card))
        for change in (dict(cost=2),dict(merge=True),dict(model=80),dict(stackFit=True),
                       dict(lineup=dict(lineup,role="叠层核心")),dict(lineup=dict(lineup,seek=True)),
                       dict(lineup=dict(lineup,triple=dict(score=8)))):
            self.assertFalse(bench_pair(plan,"水灯心",dict(card,**change)))
        self.assertFalse(bench_pair(dict(plan,occupied=7),"水灯心",card))
        plan["orders"]["lockTargets"]=["水灯心"]
        self.assertFalse(bench_pair(plan,"水灯心",card))
