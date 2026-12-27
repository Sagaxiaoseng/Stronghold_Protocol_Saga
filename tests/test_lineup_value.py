"""用原局面检查能否保留前排、转职与条件收益，避免把假设层写成实得。"""
from stronghold.paths import PROFILES
import unittest
from copy import deepcopy
from stronghold.combat.estimate import plan, fighter
from stronghold.core.board import Board
from tests.test_economy import SAFE,R11
from tests.test_focus import team
from stronghold.strategy.ratings import Ratings
from stronghold.strategy.lineup_value import attack_bonus
from stronghold.strategy.operator_traits import casts


class Formation(unittest.TestCase):
    def test_giant_position(self):
        from stronghold.combat.boss_position import encounter, hitbox
        from stronghold.core.board import planner
        def check(k,**overrides):
            key=planner.BOSS["boss_"+str(k)]["enemy"]
            return encounter(overrides,[(None,None,None,[(key,1,0,0,0,2,8,"fixed")])])
        # 卫戍协议版本的阿利斯泰尔、萨米均为 4.95×2.95，与普通版不同。
        for k in (1,3,4,6,7,8,11,12,14,15):
            center,size,armor=check(k)
            self.assertEqual((center,size),([8,3],[3,5]))
            self.assertEqual(armor,k in (1,8))
            self.assertEqual(hitbox(center,size),{(x,y) for x in range(6,11) for y in range(2,5)})
        self.assertEqual(check(10)[:2],([9,3],[3,5]))
        self.assertEqual(check(7,bossSize=[3,3])[:2],([8,3],[3,3]))
        self.assertIsNone(check(9))
        self.assertEqual(check(9,largeBoss=True)[:2],([8,2],[3,5]))
        self.assertEqual(check(12,bossCenter=[6,2],bossSize=[1,3])[:2],([6,2],[1,3]))


    def test_formation(self):
        s=dict(R11,rateNames=["风絮"])
        untouched=deepcopy(s)
        r=plan(s)[0]["economy"]["ratings"][0]
        self.assertEqual(s,untouched)
        self.assertEqual(set(r["unlocks"]),{"炎","聚合"})
        move=r["swapPlan"]
        self.assertIn(move["incoming"],("黍","老鲤"))
        self.assertNotIn("华法琳",[r["replace"],move["out"]])
        self.assertNotEqual(move["candidate"],move["pos"])
        self.assertEqual(r["layers"]["gain"],{"炎":2,"聚合":2})
        self.assertEqual(r["stack"],40)
        self.assertIsNone(r["hireOutlook"]["known"])
        self.assertEqual(r["hireOutlook"]["possible"],{"炎":8,"聚合":8})
        self.assertIsNone(Ratings(dict(s,remainingSeconds=3),SAFE).next_copy("风絮")["swapPlan"])
        self.assertIsNone(Ratings(s,dict(verdict="高危")).next_copy("风絮")["swapPlan"])

    def test_yan(self):
        u=dict(name="仇白",pos=[2,1])
        scores=[]
        for l,m in ((100,2.13),(300,3.93)):
            s=team("老鲤 黍 截云",layers={"炎":l},round=11)
            a=fighter(u,s,Board(s["map"]),[u])
            row=Ratings(s,SAFE).next_copy("仇白")
            self.assertAlmostEqual(row["outputFactor"],m)
            self.assertAlmostEqual(a["atk"]/a["baseAtk"],m)
            scores.append(row["combat"])
        self.assertGreater(scores[1],scores[0])
        self.assertEqual(attack_bonus(["炎"],{},{"炎":300},False),0)

    def test_warfarin(self):
        s=team("华法琳 折光",active={"精准":2},round=9)
        s["roster"][0].update(pos=[2,1],facing="上")
        s["roster"][1].update(pos=[1,1])
        def points(t):
            return Ratings(dict(s,waveSeconds=t),SAFE).next_copy("霍尔海雅")
        self.assertGreater(points(65)["linkDelta"],points(17)["linkDelta"])
        self.assertEqual(points(65)["supportPlan"]["aim"],[2,2])
        self.assertEqual(points(65)["supportPlan"]["casts"],7)
        self.assertEqual(casts("阿米娅（医疗）",False,200),1)
        s["roster"][0]["facing"]="下"
        self.assertIsNone(points(65)["supportPlan"]["aim"])

    def test_same_target_is_unique_per_grade(self):
        for ranks,expected in [((0,0),7),((1,1),14),((1,0),21),((0,1),21)]:
            s=team("华法琳 华法琳 霍尔海雅",active={"精准":2,"奥术":2},waveSeconds=80,round=9)
            a,b,c=s["roster"]
            a.update(pos=[1,2],facing="右",elite=bool(ranks[0]))
            b.update(pos=[2,1],facing="上",elite=bool(ranks[1]))
            c.update(pos=[2,2])
            q=Ratings(s,SAFE)
            for bond in ["精准","奥术"]:
                self.assertEqual(sum(q.hold[id(u)]["layers"]["gain"].get(bond,0) for u in (a,b)),expected)
            q=Ratings(dict(s,roster=[a,b]),SAFE)
            hint=q.next_copy("霍尔海雅")["supportPlan"]
            self.assertEqual(hint["aim"],[2,2])
            self.assertEqual(hint["conditional"]["精准"],expected)

    def test_same_grade_different_targets(self):
        s=team("华法琳 华法琳 霍尔海雅 霍尔海雅",active={"精准":2},round=9,waveSeconds=80)
        for i,u in enumerate(s["roster"]):
            u.update(pos=[i%2+1,1+i//2],facing="上")
        q=Ratings(s,SAFE)
        self.assertEqual([q.hold[id(u)]["layers"]["gain"]["精准"] for u in s["roster"][:2]],[7,7])

    def test_discount_gear(self):
        from stronghold.market.offer_value import gear_score
        q=Ratings(team("灰喉 隐德来希 角峰",round=9),SAFE)
        x=gear_score("动能单手弩",q,[])
        self.assertEqual(x["weight"],.05)
        self.assertLess(x["buyScore"],x["unweighted"])
        self.assertEqual(gear_score("见钱眼开玩偶",q,[],0)["buyScore"],60)
        self.assertEqual(gear_score("拟态物质",q,["灰喉"],0)["buyScore"],97)
        for n in ("见钱眼开玩偶","拟态物质"):
            self.assertLessEqual(gear_score(n,q,["灰喉"])["buyScore"],5)

    def test_saria_copies_self_not_original(self):
        from stronghold.strategy.operator_traits import estimate,REFERENCE
        def gain(active):
            return estimate("塞雷娅",False,active,REFERENCE,[{"name":"隐德来希"}])["gain"]
        self.assertEqual(gain({"灵巧":3}),{})
        self.assertEqual(gain({"灵巧":3,"坚守":2,"协防干员":2}),{"坚守":12})
        self.assertEqual(gain({"坚守":2}),{"坚守":12})

    def test_courtyard(self):
        from stronghold.market.economy import evaluate
        s=team("华法琳 云迹 灰喉",level=4,round=8,coins=17,upgradeCost=9,route="四合院",
               active={"灵巧":2},bondGoals={"精准":90},store=[],bans=["奇迹","远见","助力"])
        r=evaluate(s,SAFE)
        w=r["courtyard"]
        self.assertTrue(w["preferFour"])
        self.assertFalse(w["medic"])
        self.assertGreater(w["odds"][0]["buy"],w["odds"][1]["buy"])
        self.assertNotEqual(r["next"]["op"],"upgrade")
        self.assertEqual(evaluate(dict(s,store=["空弦"]),SAFE)["next"]["name"],"空弦")
        ready=dict(s,roster=s["roster"]+[dict(name="空弦"),dict(name="历阵锐枪芬")],
                   active={"灵巧":2,"远见":2})
        self.assertFalse(evaluate(ready,SAFE)["courtyard"]["preferFour"])
        self.assertNotIn("courtyard",evaluate(dict(s,route="炎灵巧"),SAFE))

    def test_warfarin_unknown_direction(self):
        s=team("华法琳 华法琳 霍尔海雅",active={"精准":2},waveSeconds=80)
        for u,pos in zip(s["roster"],([1,2],[2,1],[2,2])):
            u.update(pos=pos)
        for second,expected in [(False,7),(True,21)]:
            s["roster"][1]["elite"]=second
            q=Ratings(s,SAFE)
            self.assertEqual(sum(q.hold[id(u)]["layers"]["gain"].get("精准",0) for u in s["roster"][:2]),expected)

    def test_agility_radius_and_sources(self):
        from stronghold.strategy.lineup_value import agility_sources, agility_bonus
        field=[dict(name="华法琳",pos=[3,3]),dict(name="承曦格雷伊",pos=None),
               dict(name="灰喉",pos=[2,3],extraBond="灵巧")]
        def check(pos,count=40,n=2):
            return [u["name"] for u in agility_sources(pos,{"灵巧":n},{"灵巧":count},field)]
        self.assertFalse(check([4,4],39))
        self.assertEqual(check([4,4]),["华法琳"])
        self.assertEqual(check([4,3],39),["华法琳"])
        self.assertEqual(check([3,3]),["华法琳","灰喉"])
        self.assertFalse(check([5,3],300))
        self.assertFalse(check([3,3],93,1))
        self.assertEqual(agility_bonus({"灵巧":2},{"灵巧":93}),103)

    def test_sami_agility(self):
        import json
        from pathlib import Path
        from stronghold.live.local_turn import small
        from stronghold.market.market_plan import compact
        from stronghold.live.roll_cli import summary
        s=json.loads((PROFILES/"单人16_萨米_灵巧复核.json").read_bytes())
        old=plan(s)[0]
        self.assertEqual(old["agility"]["miss"],["新约能天使"])
        self.assertEqual(old["agility"]["bonus"],101)
        self.assertIn("新约能天使",small(s,compact(old))["agilityWarning"])
        self.assertIn("新约能天使",summary(s,dict(round=14,weights={"新约能天使":100}))["agilityWarning"])
        s["layers"]={"灵巧":93,"精准":245,"助力":122}
        field=[u for u in s["roster"] if u["pos"]]
        by={u["name"]:u for u in field}
        def rate(n):
            return fighter(by[n],s,Board(s["map"]),field)["rate"]
        before=rate("新约能天使")
        unknown=dict(s)
        unknown.pop("bossSize")
        self.assertIn("新约能天使",plan(unknown)[0]["agility"]["miss"])
        by["承曦格雷伊"]["pos"]=[6,3]
        by["霍尔海雅"]["pos"]=[5,4]
        self.assertAlmostEqual(rate("新约能天使")/before,2.03)
        for size in ([3,3],[3,5]):
            r=plan(dict(s,bossSize=size))[0]
            pos=r["bossPosition"]
            self.assertEqual(r["agility"]["coveredBy"]["新约能天使"],["承曦格雷伊"])
            self.assertFalse(r["agility"]["miss"])
            self.assertNotIn("agilityWarning",small(s,compact(r)))
            self.assertEqual(pos["support"]["华法琳"],"迷迭香")
            for n in ("新约能天使","迷迭香","霍尔海雅","承曦格雷伊"):
                self.assertIn(n,pos["hit"])
                self.assertNotIn(n,pos["uncovered"])
            for heal in pos["healing"].values():
                self.assertTrue({"新约能天使","迷迭香"}.issubset(heal))
        # 第二个来源也覆盖迷迭香时不能再给一份攻速。
        rate_one=rate("迷迭香")
        by["霍尔海雅"]["extraBond"]="灵巧"
        self.assertEqual(rate("迷迭香"),rate_one)

    def test_boss_round_16(self):
        from stronghold.combat.boss_position import hitbox
        from stronghold.market.market_plan import compact
        from pathlib import Path
        import json
        def case(word):
            p=PROFILES/f"单人16_胄_{word}站位.json"
            return json.loads(p.read_bytes())
        self.assertEqual(len(hitbox([8,2],[3,5])),15)
        self.assertIn((6,3),hitbox([8,2],[3,5]))
        self.assertNotIn((5,3),hitbox([8,2],[3,5]))
        with self.assertRaises(ValueError):
            hitbox([8,2],[2,5])
        r=plan(case("原"))[0]
        old=compact(r)["bossPosition"]
        self.assertEqual(old["miss"],["凛御银灰","锏"])
        self.assertEqual(old["uncovered"],["迷迭香"])
        self.assertEqual(old["maxStunned"],7)
        self.assertIn("华法琳",old["healRate"])
        self.assertIn("医疗",compact(r)["objective"][0])
        self.assertEqual(len(r["bossPosition"]["sustain"]),7)
        self.assertEqual(old["support"]["华法琳"],"空弦")
        self.assertIn("圣聆初雪",old["coStun"])
        self.assertTrue(old["blasts"][0]["allHealersDown"])
        self.assertEqual(compact(r)["latePlan"]["line"],"精灵谢")
        # 复算已记录的历史假设时显式给出判定中心，自动模式按实际落点上移。
        shifted=plan(case("调整"))[0]["bossPosition"]
        self.assertEqual(shifted["center"],[8,3])
        self.assertEqual(shifted["miss"],["凛御银灰"])
        for size in ([3,5],[5,3]):
            s=dict(case("调整"),bossSize=size,bossCenter=[8,2])
            fixed=plan(s)[0]["bossPosition"]
            self.assertFalse(fixed["miss"])
            self.assertFalse(fixed["uncovered"])
            self.assertEqual(fixed["maxStunned"],5)
            self.assertNotIn("圣聆初雪",fixed["coStun"])
            self.assertIn("迷迭香",fixed["coStun"])
            self.assertNotIn("precisionPace",r)
        s["roster"][0]["currentAtk"]=5000
        self.assertEqual(plan(s)[0]["bossPosition"]["priority"],["迷迭香"])
        auto=case("原")
        auto.pop("boss")
        self.assertNotIn("bossPosition",plan(auto)[0])
        self.assertFalse(Board("m03").legal(s["roster"][0],(5,3)))
        with self.assertRaises(ValueError):
            Board("m03",closed=[[5,3]],opened=[[5,3]])

    def test_transfer_and_reward(self):
        from stronghold.market.economy import evaluate
        s=team("截云 仇白 车尔尼 角峰 角峰",inventory=["炎国短刀"],level=5,round=12)
        self.assertEqual(evaluate(s,SAFE)["latePlan"]["viaPair"]["pairs"],["角峰"])
        self.assertNotIn("latePlan",evaluate(dict(s,level=4),SAFE))
        self.assertNotIn("latePlan",evaluate(dict(s,inventory=[]),SAFE))
        a=evaluate(dict(s,eliteChoices=["锏","缪尔赛思","逻各斯"]),SAFE)["next"]
        self.assertEqual((a["op"],a["name"],a["cost"]),("reward","缪尔赛思",0))

    def test_safe_pace(self):
        from stronghold.market.market_plan import compact
        s=team("角峰 华法琳 云迹 灰喉 空弦 霍尔海雅",kind="普通",round=8,map="m11",waveSeconds=52,
               twoPrecisionSeconds=65,bondGoals={"灵巧":100},layers={"灵巧":38,"精准":50},
               groups=[dict(id="enemy_1007_slime",first=0,count=4,spacing=15,gate="下")])
        s['roster'][1].update(facing="上")
        original=deepcopy(s)
        hint=compact(plan(s)[0])["precisionPace"]
        self.assertEqual(hint["requiredSeconds"],63)
        self.assertEqual(hint["delta"],{"灵巧":3})
        self.assertEqual(hint["risk"],"宽裕")
        self.assertEqual(s,original)
        for patch in [dict(benchFull=True),dict(life=3),dict(waveSeconds=64),
                      dict(twoPrecisionSeconds=62),dict(remainingSeconds=2),dict(waveSeconds=None),
                      dict(kind="未知"),dict(twoPrecisionSeconds=85)]:
            self.assertNotIn("precisionPace",plan(dict(s,**patch))[0])
        self.assertFalse(plan(dict(s,twoPrecisionSeconds=None))[0]["precisionPace"]["estimated"])

    def test_bp_16(self):
        from stronghold.strategy.team_routes import select
        s=team("",level=1,round=1,route="自动",
               bans=["乌萨斯","萨尔贡","莱塔尼亚","伊比利亚","阿戈尔","助力","远见","奇迹","突袭","聚合"],
               custom={"赤刃明霄陈":5,"莫菲丝":5,"维什戴尔":6,"新约能天使":6})
        self.assertIn("四合院",[x["name"] for x in select(s)["picks"]])

    def test_orb(self):
        s=team("截云 仇白 车尔尼",level=6)
        def quote():
            return Ratings(s,SAFE).next_copy("缪尔赛思")["transfer"]
        missing=quote()
        s["inventory"]=["炎国短刀"]
        ready=quote()
        self.assertEqual(ready["target"],"车尔尼")
        self.assertTrue(ready["unlock"])
        self.assertGreater(ready["bonus"],missing["bonus"])
        s["roster"][-1]["equipment"]=["坚守盾牌"]
        self.assertNotIn("target",quote())
        s["inventory"].append("变形同构体")
        self.assertEqual(quote()["bonus"],0)
