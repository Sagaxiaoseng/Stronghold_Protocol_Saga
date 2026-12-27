from dataclasses import replace
import unittest

from stronghold.combat.chen_boss import CHEN, Setup, enemy, required_yan, simulate, timeline
from stronghold.combat.boss_position import giant_box, scope_range
from stronghold.strategy.end_turn import formation_plan
from stronghold.tools.combat_lab import timeline as bounty
from tests.test_finisher_formation import scene


class ChenBoss(unittest.TestCase):
    def test_stats_and_size(self):
        e,hp=enemy("boss_7",0)
        self.assertEqual((hp,e["def"],e["res"]),(4444000,500,35))
        self.assertEqual(giant_box(e["id"],[7,1]),([7,2],[3,5]))
        self.assertEqual(enemy("boss_10",0)[1],9386000)
        self.assertEqual(enemy("boss_7",4)[1],26730660)

    def test_casts_and_hits(self):
        events=timeline(True,69,150,True,False,0,1)
        self.assertEqual([t for t,k in events if k=="剑气"],[13,61,109])
        self.assertEqual([t for t,k in timeline(False,69,150,True,False,0,1) if k=="剑气"],[17,66,115])
        hits,_,_=bounty(CHEN,True)
        self.assertTrue(any(t==13 and k=="sword" for t,_,k,*_ in hits))
        self.assertTrue(any(k=="weak" and r==3 for _,_,k,r,*_ in hits))
        # 每段都扣700甲，普通攻击和剑气不重复计入。
        test=simulate(Setup("boss_10",seconds=33,basics=False,swords=0),300,200)
        count=sum(k=="技能" for t,k in timeline(True,200,33,False,False,0,0))
        self.assertEqual(test["damage"],round(count*3*(627*4.06*1.8-700)))

    def test_scope_needs_distance(self):
        c=Setup("boss_10",distance=3,scope=2)
        plain=simulate(c,300,200)["damage"]
        self.assertFalse(scope_range((1,1),(4,1)))
        self.assertTrue(scope_range((1,1),(4,2)))
        for s,mult in [((1,0),1.3),((2,0),1.5),((2,2),2.25)]:
            result=simulate(replace(c,distance=3.1,scope=s[0],second_scope=s[1]),300,200)
            self.assertAlmostEqual(result["damage"],plain*mult,delta=2)
        with self.assertRaises(ValueError):
            replace(c,second_scope=2,accelerator=True)
        self.assertLess(simulate(replace(c,basics=False),300,200)["damage"],plain)

    def test_threshold_crossing(self):
        for boss in ("boss_7","boss_10"):
            for cfg in (Setup(boss),Setup(boss,scope=2,accelerator=True,distance=3.2)):
                y=required_yan(cfg,200)
                self.assertIsNotNone(simulate(cfg,y,200)["kill"])
                self.assertIsNone(simulate(cfg,y-1,200)["kill"])
                self.assertGreater(required_yan(replace(cfg,uptime=.8),200),y)
        self.assertIsNone(required_yan(Setup("boss_10"),200,ceiling=300))

    def test_coop_boost_only_on_cold_hits(self):
        c=Setup("boss_7",seconds=33,players=4)
        base=simulate(c,300,200)["damage"]
        for share in (0,.5,1):
            total=simulate(replace(c,kjerag=100,cold_share=share),300,200)["damage"]
            self.assertAlmostEqual(total,base*1.25*(1+share*1.35),delta=2)

    def test_formation_scope(self):
        s=scene("赤刃明霄陈 风絮 仇白 华法琳 卡达","炎灵巧",5)
        s["roster"][0]["equipment"]=["精准狙击镜"]
        formation=formation_plan(s)
        row=formation["after"]["finishers"][0]
        self.assertTrue(row["hit"] and row["agile"] and row["scope"])
        pos=next(u[2:4] for u in formation["units"] if u[1]==CHEN)
        self.assertTrue(scope_range(pos,s["bossCenter"]))
