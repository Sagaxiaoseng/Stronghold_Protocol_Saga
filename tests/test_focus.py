"""目标权重、装备、预算、概率与 LLM 摘要。均为离线测试。"""
from stronghold.paths import EXAMPLES
from copy import deepcopy
import json
import random
import unittest

from stronghold.core.board import shop
from stronghold.strategy.bond_goals import TUNING
from stronghold.demo import decide
from stronghold.market.economy import evaluate, pool_hit
from stronghold.tools.focus_sim import compare, GRID, TRAIN
from stronghold.live.live_plan import integrate
from stronghold.market.market_plan import compact, distribution, search_value
from stronghold.strategy.miracle import market
from stronghold.market.offer_value import gear_score, GOLD
from stronghold.strategy.ratings import Ratings, base
from tests.test_economy import SAFE
from tests.test_ratings import snapshot


def example(**kw):
    profile = json.loads((EXAMPLES/"目标评分示例.json").read_bytes())
    return {**profile,**kw}


def team(names,**kw):
    pos = [[1,1],[2,1],[3,1],[4,1],[1,3],[2,3],[3,3],[4,3]]
    return snapshot(names,pos,**{"bondGoals":{"炎":100},"hires":4,"bans":[],**kw})


class Direction(unittest.TestCase):
    def test_same_shop_different_goals(self):
        s = example()
        saved = deepcopy(s)
        cases = [decide(dict(s,bondGoals=g)) for g in ({},{"炎":100},{"莱塔尼亚":100})]
        plain,yan,leith = [o["economy"] for o in cases]
        self.assertEqual(s,saved)
        # 新版按莱塔尼亚的实际攻击加成比较。预计五次击倒时还缺治疗，第六次改变顺序。
        five=compact(decide(dict(s,bondGoals={"莱塔尼亚":100},events={"nearKills":5})))
        self.assertEqual(five["next"]["name"],"风絮")
        self.assertEqual((yan["next"]["name"],leith["next"]["name"]),("风絮","黑键"))
        seven = [compact(decide(dict(s,bondGoals={b:100},events={"nearKills":7})))
                 for b in ("炎","莱塔尼亚")]
        self.assertEqual([o["next"]["name"] for o in seven],["风絮","黑键"])
        def rows(o):
            return {v["name"]:v["rating"] for v in o["offers"] if "rating" in v}
        for focus,other,name in [(yan,leith,"风絮"),(leith,yan,"黑键")]:
            x,y,z = (rows(a)[name] for a in (plain,focus,other))
            self.assertLess(z["buyScore"],x["buyScore"])
            self.assertGreater(y["buyScore"],x["buyScore"])
            self.assertEqual(y["base"],base(name)["score"])
            self.assertEqual(y["plainBuyScore"],x["buyScore"])
        guide = compact(cases[1])
        self.assertEqual(guide["budget"]["level"],5)
        self.assertIn("风絮",[x["name"] for x in guide["targets"]])
        self.assertGreater(guide["routes"][0]["net"],guide["routes"][1]["net"])
        self.assertIn("equipment",guide)
        json.dumps(guide,allow_nan=False)
        self.assertEqual([a["option"] for a in five["closeChoices"]],["风絮","黑键"])
        self.assertEqual([a["option"] for a in compact(cases[2])["closeChoices"]],["黑键","风絮"])
        self.assertEqual([a["option"] for a in seven[1]["closeChoices"]],["黑键","风絮"])

    def test_activation_gap_and_full(self):
        dormant = Ratings(team("截云"),SAFE).next_copy("风絮")
        self.assertNotIn("炎",dormant["layers"]["gain"])
        self.assertGreater(dormant["focusDelta"],0)
        values = [Ratings(team("截云 仇白",layers={"炎":k}),SAFE).next_copy("风絮")
                  for k in (10,99,100,102)]
        self.assertGreater(values[0]["focusDelta"],dormant["focusDelta"])
        self.assertGreater(values[0]["focusDelta"],values[1]["focusDelta"])
        self.assertEqual(values[0]["layers"]["gain"]["炎"],10)
        self.assertTrue(all(x["focusDelta"]==0 for x in values[2:]))
        # 第三人点亮时额外修正可封顶，叠层分和最终购买分仍应随实际雇佣数上升。
        for names,metric in [("截云 仇白","buyScore"),("截云 仇白 黍","focusDelta")]:
            self.assertGreater(Ratings(team(names,hires=6),SAFE).next_copy("夕")[metric],
                               Ratings(team(names,hires=0),SAFE).next_copy("夕")[metric])

    def test_held_bench_and_break(self):
        s = team("截云 仇白 风絮",maxBoard=3)
        q = Ratings(s,SAFE)
        w = s["roster"][2]
        self.assertGreater(q.hold[id(w)]["focusDelta"],0)
        old = next(a for a in q.scenarios("车尔尼",False) if a[1] is w)
        dropped = q.trial("车尔尼",False,*old)
        self.assertLess(dropped["focusDelta"],0)
        self.assertIn("炎",dropped["breaks"])
        w["pos"] = None
        s["active"] = {}
        held = Ratings(s,SAFE).hold[id(w)]
        self.assertGreater(held["focusDelta"],0)
        self.assertFalse(held["layers"]["gain"])

    def test_partner_and_neutral(self):
        s=team("引星棘刺 风絮 夕 截云",active={"伊比利亚":3,"迅捷":2,"炎":3},hires=5)
        # 初始夕四周没有塞雷娅能用的格，挪开截云后才可以复制夕。
        self.assertEqual(Ratings(s,SAFE).next_copy("塞雷娅")["layers"]["link"],"引星棘刺")
        s["roster"][3]["pos"]=[5,1]
        self.assertEqual(Ratings(dict(s,bondGoals={}),SAFE).next_copy("塞雷娅")["layers"]["link"],"引星棘刺")
        row=Ratings(s,SAFE).next_copy("塞雷娅")
        self.assertEqual(row["layers"]["link"],"夕")
        self.assertGreater(row["focusDelta"],0)
        q=Ratings(team("截云 仇白"),SAFE)
        self.assertEqual(q.next_copy("卡达")["focusDelta"],0)
        self.assertLess(q.next_copy("锏")["focusDelta"],0)
        self.assertGreater(q.next_copy("魔王")["focusDelta"],0)
        self.assertGreater(Ratings(team("截云 夕 风絮 野鬃"),SAFE).next_copy("罗比菈塔")["focusDelta"],0)

    def test_auto_multiple_and_invalid(self):
        for names,chosen in [("截云",[]),("截云 仇白 风絮",["炎"]),("截云 仇白 风絮 折光 地灵 车尔尼",[])]:
            q=Ratings(team(names,bondGoals="自动"),SAFE)
            self.assertEqual(list(q.focus.need),chosen)
        q=Ratings(team("截云 仇白",bondGoals={"炎":None,"奇迹":328}),SAFE)
        self.assertEqual(len(q.focus.summary),2)
        for goals in [{"调和":10},{"炎":True},{"炎":0},{"假盟约":1},"炎"]:
            with self.assertRaises(ValueError):
                Ratings(team("截云",bondGoals=goals),SAFE)

    def test_safety_and_manual_target(self):
        dangerous = dict(verdict="高危",mass={},enemyMix=dict(air=1))
        s=team("截云 仇白",store=["风絮","灰喉"])
        x,y=[evaluate(dict(s,bondGoals=b),dangerous) for b in ({"炎":100},{})]
        self.assertEqual(x["next"],y["next"])
        self.assertEqual(x["next"]["op"],"defend")
        self.assertTrue(all(o["rating"]["focusDelta"]==0 for o in x["offers"]))
        self.assertEqual(evaluate(dict(s,targets=["灰喉"]),SAFE)["next"]["name"],"灰喉")
        boss=Ratings(team("截云 仇白",round=15),SAFE)
        self.assertLess(boss.next_copy("风絮")["focusDelta"],6)

    def test_transfer(self):
        s=example()
        obs=dict(round=9,mode=s["mode"],life=s["life"],coins=16,level=5,
                 board=s["roster"],bench=[],store=s["store"],bondGoals={"莱塔尼亚":100})
        info=integrate(obs,s)
        self.assertIn("brief",info)
        self.assertEqual(info["brief"]["focus"][0]["name"],"莱塔尼亚")
        self.assertNotIn("economy",info.get("nextIfUnchanged",{}))

    def test_auto_miracle_does_not_override_a_stated_goal(self):
        s=example(commandReady=False)
        s["roster"].extend([dict(uid=6,name="星源"),dict(uid=7,name="云迹")])
        s["active"]["奇迹"]=2
        s["layers"]["奇迹"]=110
        o=decide(s)
        self.assertEqual(o["miracle"]["next"],o["economy"]["next"])
        self.assertEqual(compact(o)["next"]["name"],"风絮")


class Shopping(unittest.TestCase):
    def test_equipment(self):
        s=team("截云 仇白 车尔尼")
        def score(n):
            return gear_score(n,Ratings(s,SAFE),[])
        self.assertEqual(score("变形同构体")["focusDelta"],0)
        s["roster"][-1]["equipment"]=["炎国短刀"]
        transfer=score("变形同构体")
        self.assertGreater(transfer["focusDelta"],0)
        self.assertEqual(transfer["target"],"车尔尼")
        s["roster"][-1]["equipment"].append("歌利亚头盔")
        self.assertEqual(score("变形同构体")["focusDelta"],0)
        self.assertEqual(score("随身身份牌")["focusDelta"],0)
        self.assertGreater(gear_score("随身身份牌",Ratings(s,SAFE),[],0)["focusDelta"],0)
        self.assertEqual(score("多功能补剂")["focusDelta"],0)
        q=Ratings(s,SAFE)
        for n in shop.GEAR:
            self.assertTrue(0<=gear_score(n,q,[])["buyScore"]<=100)
        x=evaluate(dict(s,gearChoices=["随身身份牌","双模机械臂"]),SAFE)
        self.assertEqual(x["next"]["name"],"随身身份牌")

    def test_distribution_matches_hypergeometric_and_stock(self):
        names=["风絮","黍"]
        for guarantee in (False,True):
            p=shop.Shop("个人20",5,own={"风絮":4},guarantee=guarantee,gear_held={"见钱眼开玩偶":2})
            items=[dict(name=n,cost=p.cards[n].price,value=v) for n,v in zip(names,[40,30])]
            items.append(dict(name="见钱眼开玩偶",cost=1,value=20))
            prob=distribution(p,5,items,6)
            self.assertAlmostEqual(prob[0][1],pool_hit(p,5,names[:1]))
            self.assertAlmostEqual(sum(w for v,w in prob[:2]),pool_hit(p,5,names))
            gear_hit=p.gear["见钱眼开玩偶"]/sum(p.gear.values())
            self.assertAlmostEqual(sum(w for v,w in prob),1-(1-pool_hit(p,5,names))*(1-gear_hit))
            self.assertEqual(distribution(p,5,items,0),[])
            rng=random.Random(513)
            hits=0
            for _ in range(4000):
                draw=p.draw(rng)
                hits += bool(set(names).intersection(draw["cards"]) or "见钱眼开玩偶" in draw["equipment"])
            self.assertAlmostEqual(hits/4000,sum(w for v,w in prob),delta=.025)

    def test_free_roll_and_rebate(self):
        for m in (None,100,328):
            p=shop.Shop("个人20",5,miracle=m)
            item=[dict(name="风絮",cost=3,value=40)]
            hit=pool_hit(p,5,["风絮"])
            self.assertIsNone(search_value(p,5,item,0,0))
            self.assertEqual(search_value(p,5,item,3,0),-GOLD)
            self.assertEqual(search_value(p,5,item,3,1,1),round(40*hit,2))
            self.assertEqual(search_value(p,5,item,3,1,2),round(40*hit*(1+(1-hit)*p.rebate),2))
            self.assertEqual(search_value(p,5,item,3,2,2),round(40*(1-(1-hit)**2),2))

    def test_routes(self):
        s=example(level=2,store=[])
        # 二本强牌提高了原地刷的价值，免费上三和收费上三分别检查。
        self.assertEqual(evaluate(dict(s,upgradeCost=0),SAFE)["next"]["op"],"upgrade")
        self.assertEqual(evaluate(dict(s,upgradeCost=3),SAFE)["next"]["op"],"roll")
        s=example(level=5,upgradeCost=6,coins=6,store=[])
        next_level=evaluate(s,SAFE)["comparison"][1]
        self.assertIsNone(next_level["net"])
        self.assertFalse(next_level["cards"])
        x=evaluate(dict(s,banned=["风絮"]),SAFE)
        self.assertNotIn("风絮",[c["name"] for c in x["comparison"][0]["cards"]])

    def test_keep_purchase_money_for_core(self):
        s=example(coins=4,store=["见钱眼开玩偶","黍"])
        self.assertEqual(evaluate(s,SAFE)["next"]["name"],"黍")
        self.assertEqual(evaluate(dict(s,coins=5),SAFE)["next"]["name"],"黍")

    def test_spend_combat_reserve_only_on_a_gap(self):
        s=team("卡达 褐果",protocol="夕",round=2,level=1,coins=4,bondGoals={"奥术":100},
               store=["源石溶剂","慕斯","地灵","镜匠"])
        combat=dict(verdict="临界",mass={"高危":.3},flags=["下路缺阻挡","空路需复核"],
                    enemyMix=dict(air=.35))
        a=evaluate(s,combat)
        self.assertEqual(a["next"]["name"],"镜匠")
        self.assertEqual(a["routes"][0]["wallet"],1)
        self.assertEqual(evaluate(dict(s,upgradeReserve=3),combat)["next"]["op"],"hold")

    def test_paired_trial_reproducible(self):
        self.assertIn(TUNING,GRID)
        self.assertEqual(compare(TRAIN[:1],109,20,[GRID[0],TUNING]),
                         compare(TRAIN[:1],109,20,[GRID[0],TUNING]))
