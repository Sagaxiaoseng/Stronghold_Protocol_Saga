"""BP、联动、转职与三金悬赏对照，全部离线。"""
from stronghold.paths import CALIBRATION as CALIBRATION_DIR
from copy import deepcopy
import csv
import unittest

from stronghold.core.board import planner
from stronghold.combat import bounty
from stronghold.tools.combat_lab import BENCHMARK, duel, power, timeline
from stronghold.combat.combat_rules import frenzy, burst_damage, PARAMS
from stronghold.market.economy import evaluate
from stronghold.tools.focus_sim import TRAIN, TEST, CHECK
from stronghold.strategy.operator_traits import affiliations
from stronghold.strategy.ratings import activated, counts, base, MATCHUPS, Ratings
from stronghold.strategy.team_routes import select
from tests.test_economy import SAFE,game
from tests.test_focus import team


def lineup(names="",**kw):
    s=team(names,**{"route":"自动",**kw})
    s.pop("bondGoals")
    return s


class RouteTests(unittest.TestCase):
    def test_ban_and_remaining(self):
        a=select(game(round=1,level=1))
        self.assertEqual(a["picks"][0]["name"],"炎灵巧")
        self.assertIn("四家锏",a["blocked"])
        self.assertIn("奇迹倒转",a["blocked"])
        b=select(game(bans=["炎","乌萨斯","维多利亚","谢拉格","伊比利亚","奇迹","灵巧","助力","投资人","奥术"]))
        self.assertEqual([x["name"] for x in b["picks"]],["叙拉古迅捷"])
        self.assertIn("奇迹倒转",select(lineup(protocol="阿米娅"))["blocked"])
        self.assertIn("四家锏",select(lineup(banned=["锏"]))["blocked"])

    def test_pivot(self):
        for names,target in [("风絮 夕 仇白","炎灵巧"),("华法琳 霍尔海雅 空弦","四合院"),
                             ("云迹 可露希尔 逻各斯","奇迹倒转"),("锏 魔王 薇薇安娜","四家锏")]:
            p=select(lineup(names))
            self.assertEqual(p["picks"][0]["name"],target)
            self.assertLessEqual(len(p["picks"]),2)
        s=lineup("拉普兰德 忍冬 伺夜",previousRoute="炎灵巧")
        source=deepcopy(s)
        out=evaluate(s,SAFE)
        self.assertTrue(out["routePlan"]["pivot"])
        self.assertEqual(out["routePlan"]["picks"][0]["name"],"叙拉古迅捷")
        self.assertIn("叙拉古",[x["name"] for x in out["focus"]])
        self.assertEqual(source,s)

    def test_fourth(self):
        s=lineup("锏 野鬃 初雪 车尔尼 仇白 截云",level=6,inventory=["变形同构体","炎国短刀"])
        a=select(s)["picks"][0]
        self.assertEqual(a["fourth"]["status"],"材料已齐")
        self.assertNotIn("炎",a["goals"])
        self.assertNotIn("炎",s["active"])
        s["roster"][0]["equipment"]=s.pop("inventory")
        s["active"]=activated(counts(s["roster"]))
        self.assertEqual(s["active"]["炎"],3)
        b=select(s)["picks"][0]
        self.assertEqual(b["fourth"]["name"],"炎")
        self.assertEqual(len(b["goals"]),4)
        v=Ratings(s,SAFE).current(s["roster"][0])
        self.assertEqual(v["layers"]["gain"]["炎"],8)

    def test_reprice(self):
        blank=Ratings(lineup(),SAFE)
        warf=Ratings(lineup("华法琳"),SAFE)
        for n in ("阿米娅（医疗）","空弦","薇薇安娜","霍尔海雅"):
            item=warf.next_copy(n)
            self.assertGreater(item["buyScore"],blank.next_copy(n)["buyScore"])
            self.assertIn("华法琳",item["partners"])
            self.assertGreater(item["linkDelta"],0)
        q=Ratings(lineup("华法琳",maxBoard=1),SAFE)
        swapped=next(a for a in q.scenarios("霍尔海雅",False) if a[1])
        self.assertFalse(q.trial("霍尔海雅",False,*swapped)["partners"])

    def test_early_power_and_exclusion(self):
        for n in ("镜匠","拉普兰德","圣聆初雪","Mon3tr"):
            s=lineup(level=1 if n in ("拉普兰德","镜匠") else 5,round=3,
                     route="炎灵巧",store=[n,"地灵"])
            self.assertEqual(evaluate(s,SAFE)["next"]["name"],n)
        q=Ratings(lineup("拉普兰德"),SAFE)
        self.assertIn("excluded",q.next_copy("地灵"))
        self.assertNotIn("excluded",q.next_copy("拉普兰德"))
        s=lineup("拉普兰德",store=["地灵"],level=2)
        o=evaluate(s,SAFE)
        self.assertNotEqual(o["next"].get("name"),"地灵")
        self.assertNotIn("地灵",o["routes"][0]["shortlist"])

    def test_only_one_solo_in_calibration_and_targets(self):
        for *_,names in TRAIN+TEST+CHECK:
            self.assertLessEqual(sum("独行" in affiliations(n) for n in names.split()),1,names)
        s=lineup("地灵 忍冬 伺夜",store=["拉普兰德"],target="拉普兰德",round=4,level=3)
        s["roster"][0]["pos"]=None
        s["active"]=activated(counts(s["roster"]))
        out=evaluate(s,SAFE)
        self.assertNotIn("拉普兰德",out["targets"])
        self.assertNotEqual(out["next"].get("name"),"拉普兰德")
        for route in out["routePlan"]["picks"]:
            self.assertNotIn("拉普兰德",route["seek"]+route["seen"])
        for option in out["comparison"]:
            for key in ("cards","new","focus"):
                self.assertNotIn("拉普兰德",[a["name"] for a in option[key]])

    def test_bounty_reference_ends_after_round_four(self):
        for n in ("镜匠","拉普兰德"):
            s=lineup(level=2,round=4,store=[n])
            early=Ratings(s,SAFE).next_copy(n)
            later=Ratings(dict(s,round=5),SAFE).next_copy(n)
            self.assertTrue(early["strong"])
            self.assertIn("benchmark",early)
            self.assertFalse(later["strong"])
            self.assertNotIn("benchmark",later)
            self.assertNotIn("独立强战力",later["reasons"])
            self.assertGreater(later["combat"],0)
        self.assertTrue(Ratings(lineup(level=5,round=10),SAFE).next_copy("Mon3tr")["strong"])


class CombatTests(unittest.TestCase):
    def test_power_and_windows(self):
        self.assertEqual(base("镜匠")["combat"],100)
        self.assertGreater(base("拉普兰德")["combat"],90)
        self.assertLess(base("地灵")["combat"],45)
        self.assertEqual(timeline("拉普兰德",False)[2],15.6)
        self.assertEqual(len(PARAMS),149)
        self.assertEqual(len(MATCHUPS),228)
        self.assertEqual(len(BENCHMARK),33)
        self.assertEqual(sum(v[3]==2 for v in BENCHMARK.values()),11)
        self.assertEqual(burst_damage(15),18000)
        self.assertEqual(frenzy(450,1/1.6)["hits"],6)
        self.assertEqual(frenzy(450,1/1.6,boss=True)["hits"],11)
        self.assertEqual(frenzy(450,1/1.6,seconds=20)["firstDamage"],0)

    def test_backline_and_armor(self):
        p=planner.Planner("个人20")
        e=p.stats(bounty.CATAPULT,3)
        x=duel("灰喉",False,e)
        self.assertEqual(x,duel("灰喉",False,dict(e,atk=10**6)))
        self.assertLess(x["dps"],duel("灰喉",False,dict(e,**{"def":0}))["dps"])
        self.assertEqual(duel("地灵",False,e)["dps"],duel("地灵",False,dict(e,**{"def":0}))["dps"])
        for n in ("地灵","卡达","霍尔海雅","圣聆初雪"):
            a=dict(MATCHUPS[n][0])
            self.assertEqual(power(n,False,dict(a,hold=0,lost=33)),power(n,False,dict(a,hold=45,lost=0)))

    def test_all_bounties(self):
        p=planner.Planner("个人20")
        self.assertEqual(set(BENCHMARK),set(bounty.DUELS))
        for k,v in BENCHMARK.items():
            item=bounty.score(p,k,3)
            self.assertEqual(item["duel"]["trials"],40*v[3])
            self.assertEqual(item["goldCap"],3*v[3])
            self.assertIsNone(bounty.score(p,k,6)["duel"])
        with (CALIBRATION_DIR/"三金悬赏对战.csv").open(encoding="utf-8-sig") as f:
            self.assertEqual(sum(1 for _ in csv.reader(f)),20064+1)
