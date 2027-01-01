"""三局 N20 的决策断点。只用小型局面，离线运行，无需游戏、截图或历史目录。"""
import unittest

from stronghold.combat.boss_position import hitbox
from stronghold.market.batch import batch_order
from stronghold.market.economy import evaluate, market, five_timing
from stronghold.market.offer_value import boss_equipment
from stronghold.market.roll_policy import prepare, confirmed
from stronghold.market.sale_value import sale_values, sale_warning
from stronghold.strategy.end_turn import formation_plan, finisher_value
from stronghold.strategy.finishers import CHEN, QIU
from stronghold.strategy.ratings import Ratings, activated, counts
from stronghold.strategy.operator_traits import own_casts
from tests.test_auto_batch import unit, view
from tests.test_economy import SAFE


def scene(field, bench="", **params):
    roster=[]
    for token in field.split():
        name,xy=token.split("@")
        roster.append(unit(len(roster)+1,name.rstrip("*"),list(map(int,xy)),elite=name.endswith("*")))
    for slot,name in enumerate(bench.split(),1):
        roster.append(unit(len(roster)+1,name.rstrip("*"),slot=slot,elite=name.endswith("*")))
    s=dict(round=9,level=4,life=18,coins=11,upgradeCost=9,hires=0,free=0,map="m06",
           protocol="小贾斯汀",mode="个人20",actualDifficulty=20,route="炎灵巧",boss="boss_7",
           layers={"炎":58,"灵巧":59,"精准":12},custom={CHEN:5},types=["隐匿","致命"],
           bans="伊比利亚 叙拉古 维多利亚 谢拉格 阿戈尔 助力 奇迹 不屈 奥术 聚合".split(),
           roster=roster,active=activated(counts(roster)),store=[])
    s.update(params)
    return s


def before_five(**changes):
    return scene("华法琳@21 拜松@41 卡达@22 空弦@32 仇白*@31 余@51 镜匠@52 截云@42",
                 "霜叶 冻河 灰喉",**changes)


def late_yan(**changes):
    s=scene("华法琳*@21 黍@41 风絮@22 烛煌@32 仇白*@31 余@51 隐德来希@52 夕@42",
            "截云 黍 空弦 仇白",round=13,level=5,life=11,layers={"炎":205,"灵巧":155,"聚合":20})
    return dict(s,**changes)


def policy(s, weights=None):
    return prepare(s,batch_order(s,dict(weights=weights or {CHEN:100},risk="宽裕",rolls=6,floor=1)))


def offer(s,p,name,misses=0):
    obs=view(s,["护盾无人机",name,"-","-","-","-"],frozen=False)
    return confirmed(dict(p,dryRolls=misses,paidRolls=misses),obs,obs,misses)


class ThreeSessions(unittest.TestCase):
    def test_wind_gate_even_with_money(self):
        for cash in (11,24):
            s=before_five(coins=cash)
            decision=evaluate(s,SAFE)
            self.assertFalse(decision["foundation"]["ready"])
            self.assertEqual(decision["targets"][0],"风絮")
            self.assertTrue(decision["fiveTiming"]["preferFour"])
            self.assertEqual(decision["fiveTiming"]["seek"],["风絮"])
            self.assertNotEqual(decision["next"]["op"],"upgrade")
            if cash==24:
                self.assertTrue(decision["comparison"][1]["defer"])
        p=policy(s)
        self.assertTrue(p["fiveTiming"]["preferFour"])
        self.assertEqual(offer(s,p,"风絮")["op"],"buy")
        self.assertNotEqual(offer(s,policy(s,{CHEN:100,"风絮":0}),"风絮")["op"],"buy")

    def test_owned_wind_must_work_and_no_late_or_empty_pool_deadlock(self):
        s=before_five(coins=24)
        s["roster"].append(unit(12,"风絮",slot=5))
        a=evaluate(s,SAFE)
        self.assertTrue(a["fiveTiming"]["preferFour"])
        self.assertIn("风絮",a["foundation"]["deploy"])
        self.assertNotIn("风絮",a["fiveTiming"]["seek"])
        s["roster"][-1]["pos"],s["roster"][2]["pos"]=[2,2],None
        s["active"]=activated(counts(s["roster"]))
        self.assertTrue(evaluate(s,SAFE)["foundation"]["ready"])
        for r in (9,12):
            s=before_five(round=r,coins=24)
            pool=market(s)
            if r==9:
                pool.cards.pop("风絮")
            self.assertNotIn("风絮",five_timing(s,SAFE,pool,Ratings(s,SAFE))["seek"])

    def test_stop_dry_run_keep_cheap_hires_and_buy_real_carry(self):
        s=late_yan()
        p=policy(s)
        self.assertTrue(p["hireProgress"]["stackFirst"])
        self.assertEqual(offer(s,p,"-",2)["op"],"review")
        self.assertEqual(offer(s,p,"拜松",2)["op"],"buy")
        self.assertEqual(offer(s,p,CHEN,2)["op"],"buy")
        self.assertEqual(offer(s,dict(p,free=1),"-",2).get("cost"),0)
        self.assertFalse(policy(dict(s,hires=8))["hireProgress"]["stackFirst"])
        self.assertFalse(policy(dict(s,hires=None))["hireProgress"]["stackFirst"])

    def test_explicit_bans_and_shop_turnover_stay_independent(self):
        s=late_yan()
        p=prepare(s,batch_order(s,dict(weights={CHEN:100,"拜松":0,"伊桑":0},
                                       maxTrades=0,risk="宽裕",rolls=5)))
        for n in ("拜松","伊桑"):
            self.assertNotEqual(offer(s,p,n,2)["op"],"buy")
        self.assertFalse(policy(dict(s,round=14))["hireProgress"]["stackFirst"])

    def test_three_to_five_elites_changes_only_eligible_skills(self):
        def uses(name,elite,k):
            return own_casts(dict(name=name,elite=elite),42,{"绝技":k},{})
        self.assertEqual(uses("蓝毒",True,4),uses("蓝毒",True,5))
        self.assertGreater(uses(QIU,True,5),uses(QIU,True,4))
        self.assertEqual(uses(QIU,False,5),uses(QIU,False,4))

    def test_no_shop_upgrade_for_a_sixth_yan_or_loss_when_returning_to_five(self):
        s=scene("风絮@22 仇白@31 余@51 夕@42 黍@41",level=5)
        q=Ratings(s,SAFE)
        for n in ("烛煌","魔王",CHEN):
            row=q.next_copy(n)
            self.assertNotIn("炎",row["newTiers"])
            self.assertIn(row["use"],("替换上场","整备区"))
        q=Ratings(late_yan(),SAFE)
        self.assertNotIn("炎",q.projected("空弦",False,False,
                           [u for u in q.roster if u["name"]!="烛煌"])[2])

    def test_qiu_fallback_is_a_position_weight_and_protects_the_gold(self):
        s=late_yan(round=14)
        q=Ratings(s,SAFE)
        self.assertEqual(evaluate(s,SAFE)["latePlan"]["currentCarry"],QIU)
        self.assertEqual(boss_equipment("阿戈尔重刃",q,2)["target"],QIU)
        self.assertTrue(sale_warning(sale_values(q),{4}))
        self.assertIsNone(sale_warning(sale_values(q),{11}))
        def strength(name):
            return finisher_value(name,{"炎","灵巧"},q.active,q.layers,"炎灵巧",True)
        self.assertEqual(strength(QIU),tuple(v*.5 for v in strength(CHEN)))

    def test_do_not_start_six_yan_even_via_harmony(self):
        s=late_yan(round=11,hires=3)
        self.assertEqual(s["active"]["炎"],6)
        a=formation_plan(s,width=2,passes=1)
        self.assertLess(a["after"]["active"]["炎"],6)
        self.assertTrue(any(x["name"]==QIU and x["hit"] for x in a["after"]["finishers"]))
        for sixth in ("烛煌","魔王"):
            s=scene("风絮@22 仇白@31 余@51 夕@42 黍@41 "+sixth+"@32",maxBoard=6,level=5)
            self.assertEqual(counts(s["roster"])["炎"],6)
            self.assertEqual(len(formation_plan(s,width=1,passes=1)["units"]),5)
            for u in s["roster"]:
                u["fixed"]=True
            with self.assertRaisesRegex(ValueError,"六炎"):
                formation_plan(s,width=1,passes=1)

    def test_iberia_pressure_retains_six_with_two_damage_dealers(self):
        s=scene("旅骨*@62 旅骨*@53 蓝毒*@33 流明@32 瑰盐@52 海沫*@63 深靛@42 仇白@61",
                "纯烬艾雅法拉 霍尔海雅 塞雷娅 空弦 灰喉* 镜匠* 云迹 陨星 蓝毒*",
                round=12,level=5,life=20,map="m04",route="伊比利亚",boss="boss_2",
                layers={"伊比利亚":147,"灵巧":115,"聚合":40,"精准":19},bans=[],types=["元素","复苏"])
        s["roster"][0]["facing"]="上"
        s["roster"][5]["sellPrice"]=8
        a=formation_plan(s)["after"]
        self.assertEqual(a["active"]["伊比利亚"],6)
        self.assertEqual(len(a["bluePoison"]),2)
        self.assertFalse(a["unblocked"])
        self.assertTrue(a["alchemy"])

    def test_cocoon_half_cell_and_mutual_rescue(self):
        self.assertEqual(hitbox([8,2.5],[3,5]),hitbox([8,2],[3,5]) & hitbox([8,3],[3,5]))
        with self.assertRaises(ValueError):
            hitbox([8,2.3],[3,5])
        s=scene("流明*@23 瑰盐@22 蓝毒*@43 蓝毒*@42 旅骨*@33 海沫*@53 仇白@32 棘刺@52",
                "纯烬艾雅法拉 艾丽妮 陨星 旅骨*",round=15,level=5,life=10,map="m04",route="伊比利亚",
                boss="boss_15",bossStop=[8,2.5],layers={"伊比利亚":266,"灵巧":164,"聚合":69,"精准":19},
                types=["元素","复苏"],bans=[])
        s["roster"][2]["equipment"]=["精准狙击镜","阿戈尔重刃"]
        s["roster"][0]["equipment"]=["护盾无人机"]
        a=formation_plan(s)["after"]
        self.assertEqual(len(a["bluePoison"]),2)
        self.assertTrue(all(row["bossHit"] for row in a["bluePoison"]))
        for row in a["survival"]["acidRain"]:
            if row["name"] in ("流明","瑰盐","蓝毒"):
                self.assertGreater(row["rescuers"],0)
                self.assertEqual(row["gap"],0)

    def test_matrix_block_and_effective_support(self):
        s=scene("褐果@43 华法琳@53 塞雷娅@34 拜松*@61 赤刃明霄陈@51 余@54 仇白*@52 风絮*@33",
                "赤刃明霄陈 老鲤 镜匠* 魔王 仇白* 凛御银灰",round=14,level=5,life=16,map="m05",
                boss="boss_17",layers={"炎":260,"聚合":167,"灵巧":75,"投资人":5,"坚守":13},
                types=["隐匿","折射"],bans="莱塔尼亚 伊比利亚 萨尔贡 乌萨斯 维多利亚 精准 迅捷 灵巧 奇迹 突袭".split())
        for i in (1,2):
            s["roster"][i]["facing"]="下"
        s["roster"][4]["equipment"]=["精准狙击镜"]
        a=formation_plan(s)["after"]
        self.assertEqual(a["movingBoss"]["required"],3)
        self.assertIsNotNone(a["movingBoss"]["estimatedContact"])
        self.assertTrue(all(f["hit"] and not f["scope"] for f in a["finishers"]))
        self.assertTrue(len(a["bardTargets"])>=2 or len(a["finishers"])>=2)
        self.assertLess(a["active"]["炎"],6)

    def test_pallas_only_counts_visible_links(self):
        s=scene("帕拉斯@21 仇白*@31 风絮@22 余@51",level=5,round=11,types=[],bans=[])
        fixed={u["uid"]:(tuple(u["pos"]),"右") for u in s["roster"]}
        row=formation_plan(s,_exact=fixed)["after"]["pallas"][0]
        self.assertEqual(row["target"],2)
        self.assertEqual(row["nextRest"],{"炎":9,"灵巧":18})
