"""炎队购牌和落位使用同一套余、烛煌的接敌假设，不依赖战绩目录。"""
import unittest
from stronghold.combat.estimate import unit_work

from stronghold.market.roll_policy import freeze_target, prepare
from stronghold.strategy import yu
from stronghold.strategy.end_turn import formation_plan
from stronghold.strategy.operator_traits import estimate
from stronghold.strategy.ratings import Ratings, counts, activated
from tests.test_finisher_routes import state, SAFE


def midgame():
    s=state("仇白 风絮 帕拉斯 烛煌 机械师 佩佩 云迹 W",map="m12",route="炎灵巧",
            layers={"炎":98,"灵巧":125,"迅捷":12},coins=7,hires=2,life=14)
    for i,(u,xy) in enumerate(zip(s["roster"],(31,22,21,32,34,41,24,14)),1):
        u.update(uid=i,elite=i<=2,pos=list(divmod(xy,10)),facing="右")
    s["active"]=activated(counts(s["roster"]))
    return s


def mix(air=.267):
    return dict(verdict="临界",mass={},enemyMix=dict(air=air,crowd=.598))


class YuValue(unittest.TestCase):
    def test_lappland_cast_time_does_not_change_yu_first_contact(self):
        path=[(5,2),(4,2),(3,2),(2,2)]
        lane=frozenset(path[1:-1])
        enemy=dict(fly=False,block=1,interval=2,aspd=100,speed=1,damage=["PHYSIC"],
                   atk=300,hp=12000,res=20)
        enemy["def"]=80
        front=dict(name="余",pos=(4,2),block=3,med=False,elite=False,box=lane,
                   arts=False,pierce=1,atk=550,baseAtk=500,rate=.8,skill="",
                   extra_arts=0,defense=250,hp=3000)
        lappland=dict(front,name="拉普兰德",pos=(3,2),skill="狼魂",solo=True,rate=1.15)
        first=unit_work([lappland,front],enemy,lane,path)
        self.assertEqual(first,unit_work([front,lappland],enemy,lane,path))

    def test_shop_compares_real_frontliner_with_trade(self):
        order=dict(round=11,weights={"余":65},low=62,high=96,rolls=3)
        table=prepare(midgame(),order)["table"]
        self.assertGreaterEqual(table["余"]["score"],90)
        self.assertGreater(table["余"]["score"],table["幽灵鲨"]["score"])
        self.assertTrue(table["余"]["yu"]["talentDamage"])
        order["weights"]["余"]=0
        self.assertEqual(prepare(midgame(),order)["table"]["余"]["score"],0)

    def test_no_burn_for_air_or_zero(self):
        y=Ratings(midgame(),mix(1)).next_copy("余")
        self.assertEqual(y["layers"]["gain"],{})
        self.assertLess(y["buyScore"],62)
        s=midgame()
        s["events"]={"bursts":0}
        y=Ratings(s,mix()).next_copy("余")
        self.assertEqual(y["yu"]["localBursts"],0)
        self.assertEqual(y["yu"]["ammo"],0)
        self.assertEqual(y["yu"]["talentDamage"],0)

    def test_contact_coverage_and_global_effect(self):
        q=Ratings(midgame(),mix())
        ally=dict(name="烛煌",elite=False,pos=[3,2],facing="右")
        def check():
            return yu.forecast(q,False,q.active,[ally],(4,1),q.ctx)
        local=check()
        self.assertGreater(local["blazeLayers"],0)
        self.assertGreater(local["ammo"],0)
        ally["facing"]="左"
        remote=check()
        self.assertEqual(remote["blazeLayers"],0)
        self.assertEqual(remote["talentDamage"],local["talentDamage"])
        self.assertEqual(remote["ammo"],local["ammo"])
        blocked=yu.forecast(q,False,q.active,[ally,dict(name="黍",pos=[5,1])],(4,1),q.ctx)
        self.assertEqual(blocked["burns"],0)
        self.assertEqual(yu.forecast(q,False,q.active,[ally],(1,4),q.ctx)["burns"],0)

    def test_deployment_and_reverse_order(self):
        s=midgame()
        s["roster"][5]["name"]="余"
        s["active"]=activated(counts(s["roster"]))
        q=Ratings(s,mix())
        self.assertIn("余",q.hold[id(s["roster"][3])]["partners"])
        self.assertGreater(q.hold[id(s["roster"][3])]["layers"]["gain"]["炎"],0)
        layout=formation_plan(s,width=2,passes=1)
        self.assertGreater(layout["before"]["yuBursts"][6],0)
        self.assertGreater(layout["before"]["yuBursts"][4],0)
        s["roster"].pop(3)
        s["active"]=activated(counts(s["roster"]))
        row=Ratings(s,mix()).next_copy("烛煌")
        self.assertGreater(row["yu"]["talentDamage"],0)
        self.assertGreater(row["layers"]["gain"]["炎"],0)

    def test_bench_and_duplicates(self):
        s=midgame()
        for u in s["roster"]:
            u["fixed"]=True
        y=Ratings(s,mix()).next_copy("余")
        self.assertEqual(y["use"],"整备区")
        self.assertEqual(y["layers"]["gain"],{})
        self.assertLess(y["buyScore"],76)
        self.assertIn("checkFit",y)
        s=midgame()
        s["roster"].append(dict(name="余",uid=9,pos=None))
        self.assertFalse(Ratings(s,mix()).next_copy("余")["lineup"]["routePriority"])

    def test_non_yan_only_needs_tank(self):
        s=state("华法琳 霍尔海雅 空弦",route="四合院",layers={},coins=9)
        score=Ratings(s,SAFE).next_copy("余")["buyScore"]
        self.assertTrue(60<=score<=75,score)

    def test_defended_lanes_skip_paid_pair_but_allow_first_gold(self):
        s=midgame()
        s["roster"][5].update(name="余")
        s["active"]=activated(counts(s["roster"]))
        row=Ratings(s,mix()).next_copy("余")
        self.assertIn("没有额外阻挡",row["defer"])
        self.assertEqual(row["lineup"]["intent"],0)
        self.assertNotIn("defer",Ratings(dict(s,target="余"),mix()).next_copy("余"))
        s["roster"].append(dict(name="余",uid=9,pos=None,slot=1))
        row=Ratings(s,mix()).next_copy("余")
        self.assertTrue(row["elite"])
        self.assertNotIn("defer",row)
        self.assertFalse(row["lineup"]["triple"]["rewardOnly"])

    def test_gold_yu_prefers_existing_blocker_and_never_locks_spare(self):
        s=midgame()
        s["roster"][5].update(name="余",elite=True)
        spare=s["roster"][4]
        spare.update(pos=None,slot=1)
        s["active"]=activated(counts(s["roster"]))
        danger=dict(mix(),flags=["前排承压"],coverage={"unguarded":["上"]})
        row=Ratings(s,danger).next_copy("余")
        self.assertIn("机械师",row["defer"])
        order=dict(round=11,weights={"余":100},lockTargets=["余"],rolls=1,low=60,high=85)
        plan=prepare(s,order)
        self.assertEqual(plan["table"]["余"]["score"],0)
        self.assertIsNone(freeze_target(plan,dict(store=["余"]),1))
        for key in ("benchOnly","unavailable"):
            spare[key]=True
            row=Ratings(s,danger).next_copy("余")
            self.assertNotIn("defer",row)
            self.assertIn("换位",row["checkFit"])
            del spare[key]

    def test_gifted_pair_after_gold_is_valued_as_reward(self):
        s=midgame()
        s["roster"][5].update(name="余",elite=True)
        s["roster"].extend(dict(name="余",uid=8+i,pos=None,slot=i) for i in (1,2))
        s["active"]=activated(counts(s["roster"]))
        row=Ratings(s,mix()).next_copy("余")
        self.assertTrue(row["lineup"]["triple"]["rewardOnly"])
        self.assertEqual(row["lineup"]["triple"]["cost"],3)
        self.assertLessEqual(row["buyScore"],70)

    def test_initial_delay_and_cap(self):
        self.assertFalse(yu.windows("余",False,20))
        self.assertEqual(yu.windows("余",True,42),((15,35),))
        for elite in [False,True]:
            gain=estimate("余",elite,{"炎":3},dict(bursts=17,waveSeconds=42),[])["gain"]
            self.assertEqual(gain["炎"],16 if elite else 8)
        q=Ratings(midgame(),mix())
        f=yu.forecast(q,False,q.active,[dict(name="烛煌",pos=[3,2])],(4,1),dict(q.ctx,waveSeconds=23))
        self.assertEqual(f["ammo"],0)
