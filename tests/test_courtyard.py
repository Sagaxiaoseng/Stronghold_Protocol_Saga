import unittest
from unittest.mock import patch

from stronghold.autonomous.game_state import new_round
from stronghold.core.board import DIRECTIONS
from stronghold.strategy.end_turn import courtyard_links, courtyard_safe, formation_plan
from tests.test_stack_plan import state


class Courtyard(unittest.TestCase):
    def test_reposition_preserves_lanes_and_healing(self):
        prior = dict(unblocked=["上"], unhealed=[22], terrain={"unsafe": 0})
        self.assertTrue(courtyard_safe(prior, dict(prior, unblocked=[])))
        self.assertFalse(courtyard_safe(prior, dict(prior, unblocked=["下"])))
        self.assertFalse(courtyard_safe(prior, dict(prior, unblocked=["上", "下"])))
        self.assertFalse(courtyard_safe(prior, dict(prior, unhealed=[18])))
        self.assertFalse(courtyard_safe(prior, dict(prior, terrain={"unsafe": 1})))

    def test_flag_persists_without_forcing_the_route(self):
        s = state("空弦 华法琳", round=7, level=4, actualDifficulty=20, route="自动", courtyard=True)
        obs = dict(round=8, level=4, actualDifficulty=20, life=15, coins=10)
        carried = new_round(s, obs)
        self.assertTrue(carried["courtyard"])
        self.assertEqual(carried["route"], "自动")
        self.assertNotIn("courtyard", new_round({k: v for k, v in s.items() if k != "courtyard"}, obs))

    def test_sources_and_blocker(self):
        poses = {1: ((3, 3), "右"), 2: ((2, 3), "右"), 3: ((1, 2), "右"),
                 4: ((1, 4), "右"), 5: ((4, 3), "左"), 6: ((1, 1), "右")}
        legal = {i: {(x, y) for x in range(1, 8) for y in range(1, 5)} for i in poses}
        rank = {2: 1, 3: 2, 4: 1, 6: 1}
        plans = list(courtyard_links(poses, {2,3,6}, {4}, [1], rank, legal, {5}))
        self.assertTrue(plans)
        for p in plans:
            self.assertEqual(len({pos for pos, face in p.values()}), len(p))
            for i in (1,5,6):
                self.assertEqual(p[i], poses[i])
            for i in (2,3,4):
                (x,y),face = p[i]
                dx,dy = DIRECTIONS[face]
                self.assertEqual((x+dx,y+dy), (3,3))
        legal[4] = {(7, 1)}
        self.assertFalse(list(courtyard_links(poses,{2,3},{4},[1],rank,legal,set())))
        self.assertFalse(list(courtyard_links(poses,{2,6},set(),[1],rank,legal,set())))
        self.assertFalse(list(courtyard_links(poses,{2,3},{4},[1],rank,legal,{3})))

    def test_only_during_stacking(self):
        s = state("空弦 云迹 华法琳 华法琳* 阿米娅（医疗） 霍尔海雅 镜匠 陨星",
                  round=8, level=5, actualDifficulty=20, route="四合院", custom={}, types=[])
        with patch("stronghold.strategy.end_turn.courtyard_links", wraps=courtyard_links) as search:
            result = formation_plan(s)
            self.assertTrue(search.called)
            self.assertFalse(result["after"]["unblocked"])
            self.assertTrue(result["after"]["archers"][0]["canAttack"])
            search.reset_mock()
            formation_plan(dict(s, route="自动"))
            formation_plan(dict(s, round=15))
            self.assertFalse(search.called)
