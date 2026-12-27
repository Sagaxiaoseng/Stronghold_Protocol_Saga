"""全干员离线评分与局面差分回归，无需启动游戏。"""
from copy import deepcopy
import csv
from pathlib import Path
import tempfile
import unittest

from stronghold.core.board import shop
from stronghold.demo import decide, render
from stronghold.market.economy import evaluate
from stronghold.live.live_plan import infer_active, integrate
from stronghold.strategy import ratings as rt
from stronghold.strategy.operator_traits import DATA, casts
from tests.test_economy import game, TEAM, R11, SAFE


def snapshot(names="", positions=(), **kw):
    s = game(names,**kw)
    for unit,pos in zip(s["roster"],positions):
        unit["pos"] = pos
    if "active" not in kw:
        s["active"] = infer_active(s["roster"])
    return s


class Reference(unittest.TestCase):
    def test_every_card_both_ranks(self):
        self.assertEqual(len(DATA),228)
        self.assertEqual(len(shop.PRESET),142)
        self.assertEqual(len(shop.CUSTOM),76)
        q=rt.Ratings(R11,SAFE)
        for n in DATA:
            for elite in [False,True]:
                row = rt.base(n,elite)
                self.assertEqual(row["score"],rt.weighted([row[k] for k in rt.DIMENSIONS],(45,30,25)))
                self.assertTrue(all(0<=row[k]<=100 for k in rt.DIMENSIONS))
            dyn = q.next_copy(n)
            self.assertTrue(0<=dyn["buyScore"]<=100)
            self.assertNotEqual(n,dyn["replace"])

    def test_export_uses_current_pool(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/"all.csv"
            rt.export(path,R11)
            with path.open(encoding="utf-8-sig") as f:
                rows = {x["干员"]:x for x in csv.DictReader(f)}
            self.assertEqual(set(rows),set(DATA))
            self.assertEqual(rows["赤刃明霄陈"]["普通店状态"],"可抽")
            self.assertEqual(rows["维什戴尔"]["普通店状态"],"需上本")
            self.assertEqual(rows["预备干员-先锋"]["购买分"],"")
            self.assertEqual(rows["承曦格雷伊"]["已持有原卡"],"2")
            self.assertEqual(rows["承曦格雷伊"]["余量"],"12")
            self.assertEqual(rows["承曦格雷伊"]["预计用途"],"可上场")
            self.assertTrue(any(x["普通店状态"]=="禁用" and not x["购买分"] for x in rows.values()))


class Situation(unittest.TestCase):
    def test_swap_bench_bond_no_double_count(self):
        s = snapshot("云迹",[[2,1]],maxBoard=1)
        q = rt.Ratings(s, SAFE)
        self.assertIn("奇迹",q.next_copy("星源")["unlocks"])
        self.assertNotIn("奇迹",q.next_copy("云迹")["unlocks"])
        self.assertNotIn("奇迹",q.next_copy("复奏").get("breaks",[]))
        self.assertNotIn("奇迹",rt.Ratings(snapshot("云迹 星源"),SAFE).next_copy("复奏")["unlocks"])

    def test_r10_same_shop(self):
        s = snapshot(TEAM+" 承曦格雷伊",[[1,1],[2,2],[3,1],[4,1],[1,2],[2,1],[3,3],[4,3]],
                     round=10,coins=15,store=["见钱眼开玩偶","星源","奥尔佳","乌啾","锡人","黍"],
                     layers={"助力":86,"灵巧":43,"精准":39,"坚守":36})
        frozen = deepcopy(s)
        a = decide(s)["economy"]
        self.assertEqual(s,frozen)
        s["roster"].append(dict(name="云迹",uid=21))
        b = decide(s)["economy"]
        self.assertEqual(a["next"]["op"],"roll")
        self.assertEqual(b["next"]["name"],"星源")
        x,y = [z["offers"][1]["rating"] for z in (a,b)]
        self.assertEqual(x["base"],y["base"])
        self.assertLess(x["bond"],y["bond"])
        self.assertIn("奇迹",y["bench"]["unlocks"])

    def test_held_and_buy(self):
        s = snapshot("仇白",[[1,1]],maxBoard=1,active={"炎":3,"灵巧":2})
        model = rt.Ratings(s,SAFE)
        self.assertEqual(model.current(s["roster"][0])["layers"]["acquire"],{})
        self.assertEqual(model.next_copy("仇白")["layers"]["acquire"],{"炎":6,"灵巧":6})
        self.assertEqual(model.next_copy("仇白")["combat"],0)
        q = rt.Ratings(snapshot("星极"),SAFE)
        self.assertTrue(q.next_copy("星极")["elite"])
        q = rt.Ratings(snapshot("承曦格雷伊*"),SAFE)
        self.assertFalse(q.next_copy("承曦格雷伊")["elite"])

    def test_timing(self):
        self.assertEqual([casts("云迹",False,t) for t in [13,14,62,63]],[0,1,1,2])
        s = snapshot("星源",waveSeconds=63,active={"灵巧":2})
        v = rt.Ratings(s,SAFE).next_copy("云迹")
        self.assertEqual(v["layers"]["gain"],{"奇迹":6,"灵巧":6})
        self.assertEqual(rt.Ratings(dict(s,waveSeconds=20),SAFE).next_copy("云迹")["layers"]["gain"]["奇迹"],3)

    def test_hires_and_scope(self):
        s = snapshot("风絮 夕",[[3,1],[2,3]],active={"炎":3,"聚合":2,"奥术":2},hires=10)
        a,b = rt.Ratings(s,SAFE).hold.values()
        self.assertEqual(a["layers"]["gain"],{"炎":16,"聚合":16})
        self.assertEqual(b["layers"]["gain"],{"炎":20,"奥术":20})
        s["roster"][0]["pos"]=None
        self.assertEqual(list(rt.Ratings(s,SAFE).hold.values())[0]["stack"],0)
        q=rt.Ratings(snapshot("野鬃",[[3,3]],active={"卡西米尔":3,"助力":2}),SAFE)
        self.assertEqual(list(q.hold.values())[0]["layers"]["gain"],{"卡西米尔":1})

    def test_support_aim(self):
        s=snapshot("华法琳 霍尔海雅",[[1,2],[2,2]],waveSeconds=80,active={"奥术":2,"精准":2})
        u = s["roster"][0]
        u["facing"]="右"
        v=rt.Ratings(s,SAFE).current(u)
        self.assertEqual(v["layers"]["gain"],{"奥术":7,"精准":7})
        u["facing"]="上"
        self.assertEqual(rt.Ratings(s,SAFE).current(u)["stack"],0)
        u.pop("facing")
        s["roster"][1]["pos"]=[4,3]
        self.assertEqual(rt.Ratings(s,SAFE).current(u)["stack"],0)

    def test_counting(self):
        s=snapshot("水灯心 拉普兰德 夕 截云 魔王 承曦格雷伊* 承曦格雷伊*",[[1,i] for i in range(1,8)])
        self.assertNotIn("独行",s["active"])
        self.assertEqual(s["active"]["绝技"],2)
        self.assertEqual(s["active"]["炎"],3)
        self.assertEqual(s["active"]["精准"],2)

    def test_flight_and_armor(self):
        def against(name):
            result=decide(snapshot(round=3,level=2,bans=[],store=["承曦格雷伊","灰喉","卡达","蛇屠箱"],
                    groups=[dict(id=name,count=12,gate="上",first=1,spacing=1)]))
            self.assertIn("战力 / 叠层 / 羁绊",render(result))
            return result["economy"]
        sky,ground,armored = map(against,["妖怪","冒失的小弟","自制投石机"])
        self.assertEqual(sky["defenseCandidate"],"灰喉")
        self.assertEqual(armored["defenseCandidate"],"蛇屠箱")
        a,b,c=({x["name"]:x["rating"]["combat"] for x in z["offers"]} for z in (sky,ground,armored))
        self.assertGreater(a["灰喉"],b["灰喉"])
        self.assertLess(a["承曦格雷伊"],b["承曦格雷伊"])
        self.assertGreater(c["卡达"],b["卡达"])
        self.assertLess(c["灰喉"],b["灰喉"])

    def test_guardrails(self):
        self.assertEqual(evaluate(snapshot(store=["灰喉"]),SAFE)["next"]["op"],"check")
        self.assertEqual(evaluate(snapshot(level=2,store=["华法琳"]),SAFE)["next"]["op"],"check")
        s = snapshot("华法琳",[[3,1]],maxBoard=1,store=["水灯心"],rateNames=["风絮"])
        s["roster"][0]["keep"]=True
        r = evaluate(s,SAFE)
        self.assertEqual(r["offers"][0]["rating"]["use"],"整备区")
        self.assertEqual(r["ratings"][0]["name"],"风絮")
        self.assertLess(rt.weights(9,False,True)[0],rt.weights(9,True,False)[0])
        self.assertGreater(rt.weights(14,False,True)[0],rt.weights(9,True,False)[0])

    def test_live(self):
        obs=dict(round=8,level=4,life=12,coins=11,store=["星源"],board=[],bench=[{"name":"云迹"}],
                 rateNames=["华法琳"],events={"rolls":4})
        r=integrate(obs,game())
        self.assertEqual(r["decision"]["economy"]["ratings"][0]["name"],"华法琳")
        self.assertNotIn("economy",r["nextIfUnchanged"])


if __name__=="__main__":
    unittest.main()
