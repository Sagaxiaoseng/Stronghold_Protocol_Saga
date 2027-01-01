from types import SimpleNamespace
from unittest import TestCase

from stronghold.combat.boss_survival import Survival
from stronghold.market.offer_value import boss_equipment


class CoreReplay(TestCase):
    def setUp(self):
        self.blue=dict(name="蓝毒",uid=1,pos=(4,3),elite=True,equipment=["精准狙击镜"])
        self.ratings=SimpleNamespace(field=[self.blue],s={"round":15,"layers":{"伊比利亚":266}})

    def test_scope_allows_knife_then_no_overwrite(self):
        offer=boss_equipment("炎国短刀",self.ratings,2)
        self.assertEqual(offer["targetPos"],(4,3))
        self.assertTrue(offer["bossGear"])
        self.assertIsNone(boss_equipment("精准狙击镜",self.ratings,2))
        self.blue["equipment"].append("阿戈尔重刃")
        self.assertIsNone(boss_equipment("炎国短刀",self.ratings,2))

    def test_no_early_exception_or_unrelated_gear(self):
        self.assertIsNone(boss_equipment("歌利亚头盔",self.ratings,2))
        self.ratings.s["round"]=13
        self.assertIsNone(boss_equipment("阿戈尔重刃",self.ratings,2))

    def test_terminal_search_respects_price_and_dry_limit(self):
        from stronghold.market.batch import batch_order
        from stronghold.market.roll_policy import prepare, decide
        units=[dict(uid=i+1,name=n,elite=elite,pos=p,facing="右",equipment=[]) for i,(n,elite,p) in enumerate([
            ("流明",True,[2,3]),("瑰盐",False,[2,2]),("蓝毒",True,[4,3]),("蓝毒",True,[4,2]),
            ("旅骨",True,[3,3]),("海沫",True,[5,3]),("仇白",False,[3,2]),("棘刺",False,[5,2])])]
        s=dict(round=15,level=5,coins=11,actualDifficulty=20,mode="个人20",life=10,
               map="m04",boss="boss_15",protocol="小贾斯汀",hires=0,free=0,roster=units,
               layers={"伊比利亚":266,"灵巧":164,"聚合":69},bans=[],types=["复苏","元素"],store=[])
        order=batch_order(s,dict(weights={"炎国短刀":98},dynamicTargets=False,gearLast=True,floor=0))
        p=prepare(s,order)
        obs=dict(round=15,level=5,actualDifficulty=20,life=10,screen="shop",coins=11,remaining=0,
                 issues=[],frozen=False,store=["莱塔尼亚小鼓","夜莺","复奏","车尔尼","艾雅法拉","角峰"])
        self.assertEqual(decide(p,obs)["op"],"roll")
        self.assertNotEqual(decide(dict(p,dryRolls=3),obs)["op"],"roll")
        self.assertNotEqual(decide(dict(p,coins=1),dict(obs,coins=1))["op"],"roll")
        obs["store"][0]="炎国短刀"
        self.assertEqual(decide(p,obs)["op"],"buy")

    def test_rain_and_floor_are_additive(self):
        b=dict(name="假想敌：茧",atk=700,magic=False,skills={"AcidRain":{"damage":75,"interval":.5}})
        board=SimpleNamespace(grid={(4,3):"!",(3,3):"."})
        surv=Survival(b,board,{1:self.blue},{},{})
        def run(p):
            return surv.score({1:(p,"右")},{1:set()},True)
        ore,flat=run((4,3)),run((3,3))
        self.assertEqual(ore["acidRain"][0]["baseDps"],220)
        self.assertEqual(flat["acidRain"][0]["baseDps"],150)
        self.assertLess(ore["score"],flat["score"])

    def test_medics_need_each_other_during_rain(self):
        b=dict(name="假想敌：茧",atk=700,magic=False,skills={"AcidRain":{"damage":75,"interval":.5}})
        units={1:self.blue,2:dict(name="流明",elite=True),3:dict(name="瑰盐")}
        surv=Survival(b,SimpleNamespace(grid={}),units,{"聚合":2},{"聚合":69})
        m={1:((4,3),"右"),2:((2,3),"右"),3:((2,2),"右")}
        protected=surv.score(m,{1:set(),2:{(2,2),(4,3)},3:{(2,3),(4,3)}},True)
        apart=surv.score(m,{1:set(),2:set(),3:set()},True)
        self.assertGreater(protected["score"],apart["score"])
        self.assertEqual(protected["acidRain"][0]["gap"],0)
