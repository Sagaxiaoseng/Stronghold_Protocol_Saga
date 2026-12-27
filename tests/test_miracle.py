"""离线回归，覆盖估算、真实 BP 例外、逐步行动以及随机模型的守恒。"""
from stronghold.paths import EXAMPLES
import json
import csv
from collections import Counter
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest

from stronghold.demo import decide, render
from stronghold.combat.estimate import shopping, SAFE
from stronghold.live.live_plan import integrate
from stronghold.strategy.miracle import BASE, ROWS, CAP, M, I, H, V, CLOUD, LOGOS, EYJA, targets, rate, market, decide_miracle
from stronghold.tools.miracle_sim import Pools, Run, event_layers, experiment, SCENARIOS, group_stats, export
from stronghold.strategy.miracle_opening import FUND, PROMOTE, COPY, canonical
from stronghold.strategy.miracle import cloud_timing, cast_windows, chase_targets, save_for_roll, priority
from stronghold.tools.miracle_sim import support_field

SAMPLE = (EXAMPLES/"奇迹示例.json")
CALM = {"mass": {"高危": 0}, "life": 16, "verdict": SAFE, "action": "生存优先"}


def sample(**changes):
    return dict(json.loads(SAMPLE.read_bytes()), **changes)


def guide(**changes):
    return decide_miracle(sample(**changes), CALM)


class Decision(unittest.TestCase):
    def test_stall_and_second_cast(self):
        self.assertEqual([cast_windows(r) for r in (4,5,6,10,11,15)],[1,2,2,2,3,1])
        self.assertEqual(cast_windows(5,6),1)
        a=sample(round=5,roster=[dict(name=CLOUD,pos=[3,3],elite=False),
                                  dict(name=CLOUD,pos=[4,4],elite=True)])
        self.assertEqual([x["baseLayers"] for x in cloud_timing(a,True)],[6,12])
        self.assertEqual([x["baseLayers"] for x in cloud_timing(a,False)],[3,6])
        self.assertEqual([x["casts"] for x in cloud_timing(dict(a,waveSeconds=60),True)],[1,2])
        self.assertEqual([x["casts"] for x in cloud_timing(dict(a,waveSeconds=63),True)],[2,2])
        self.assertFalse(any(x["baseLayers"] for x in cloud_timing(dict(a,active={}),True)))

    def test_save_for_key_support(self):
        self.assertTrue(save_for_roll("华法琳",95,5,3,0,220,("佩佩",),4))
        self.assertFalse(save_for_roll("佩佩",137,5,4,0,220,("佩佩",),4))
        self.assertFalse(save_for_roll("渡桥",77,5,3,0,130,("佩佩",),4))
        self.assertFalse(save_for_roll("渡桥",77,4,3,0,260,("佩佩",),4))
        a=guide(round=12,level=5,coins=5,free=1,layers={M:220,I:65,V:32},store=["华法琳"])
        self.assertEqual(a["next"]["op"],"refresh")
        self.assertIn(a["next"]["name"],a["chase"])
        b=guide(round=12,level=5,coins=5,free=1,layers={M:220,I:65,V:32},store=["华法琳","佩佩"])
        self.assertEqual(b["next"]["name"],"佩佩")

    def test_opening_gate(self):
        self.assertEqual(canonical("缪尔赛斯"), PROMOTE)
        self.assertEqual(canonical("小贾斯汀「私募基金」"), FUND)
        self.assertEqual(canonical("幻画为真"), COPY)
        self.assertIsNone(canonical("夕阳"))
        for protocol in ("阿米娅", "", "御守之力"):
            for strategy in ("自动","奇迹"):
                out=decide(sample(protocol=protocol,strategy=strategy))
                self.assertNotIn("miracle",out)
                self.assertIn("通用推演",out["miracleSkip"])
        for name in (FUND,"缪尔赛斯",COPY):
            out=decide(sample(protocol=name,strategy="自动"))
            self.assertEqual(out["miracle"]["opening"]["name"],canonical(name))

    def test_command_readiness(self):
        now=dict(round=6,level=2,currentCommand=None,coins=4,store=[],layers={M:14},active={M:2})
        a=guide(**now,protocol=FUND,commandCooldown=0)
        self.assertEqual((a["next"]["op"],a["next"]["expectedGold"]),("command",3.5))
        self.assertNotEqual(guide(**now,protocol=FUND,commandReady=True,commandCooldown=1)["next"]["op"],"command")
        self.assertNotEqual(guide(**now,protocol=FUND)["next"]["op"],"command")
        self.assertNotEqual(guide(**now,openingProtocol=FUND,protocol="御守之力",commandReady=True)["next"]["op"],"command")
        for name,elite in [(PROMOTE,False),(COPY,True)]:
            u=dict(name=CLOUD,uid=17,elite=elite,pos=[3,3])
            case=dict(now,protocol=name,roster=[u],commandReady=True)
            a=guide(**case)
            self.assertEqual((a["next"]["op"],a["next"]["uid"]),("command",17))
            self.assertNotEqual(guide(**case,commandUsed=True)["next"]["op"],"command")
            self.assertNotEqual(guide(**dict(case,roster=[dict(u,elite=not elite)]))["next"]["op"],"command")

    def test_end_targets(self):
        self.assertEqual(list(ROWS), list(range(1,16)))
        for r, row in ROWS.items():
            for value,(lo,hi) in zip(row[1:4],targets(r).values()):
                self.assertLessEqual(lo, value)
                self.assertLessEqual(value, hi)
        self.assertEqual([(e["threshold"],e["round"]) for e in BASE["checkpoints"]
                          if e["bond"]==M], [(100,11),(200,13),(328,14)])
        self.assertEqual([r[2] for r in BASE["rounds"][10:13]], [11,43,107])

    def test_earned_credit_at_limit(self):
        self.assertEqual(CAP,328)
        self.assertAlmostEqual(rate(300),.93)
        self.assertLess(rate(327),1)
        self.assertEqual(rate(328),1)
        self.assertEqual(rate(None),0)
        q = shopping(sample(coins=2,target=LOGOS), SAFE)
        self.assertEqual((q["price"],q["freeRate"],q["buy"],q["expectedFee"]),(2,1,1,0))
        self.assertEqual(shopping(sample(coins=2,target=LOGOS,free=0),SAFE)["buy"],0)
        self.assertEqual(guide(coins=2,store=[])["next"]["op"],"refresh")
        self.assertEqual(guide(coins=2,free=0,store=[])["next"]["op"],"hold")

    def test_grey_is_not_global_lockout(self):
        q = market(sample())
        self.assertTrue(q.guarantee)
        self.assertGreater(q.target(CLOUD).remaining,0)
        self.assertTrue(q.target("星源").banned)
        self.assertEqual(guide(roster=[],active={},layers={},banned=[CLOUD])["next"]["op"],"pivot")
        self.assertEqual(guide(roster=[],active={},layers={},bans=SCENARIOS["云迹禁用"]["bans"])["next"]["op"],"pivot")
        self.assertEqual(market(sample(active={})).rebate,0)
        self.assertFalse(market(sample(layers={M:99})).guarantee)
        self.assertTrue(market(sample(layers={M:100})).guarantee)

    def test_buy_effects(self):
        report=decide(sample())
        a=report["miracle"]["next"]
        self.assertEqual((a["op"],a["slot"],a["cost"]),("buy",6,2))
        self.assertEqual((a["gain"]["奥术"],a["gain"][V]), (30,15))
        self.assertIn("逻各斯", render(report))
        self.assertEqual(guide(store=["锏"])["next"]["gain"]["谢拉格"],24)
        self.assertEqual(guide(layers={M:199,I:99,V:80})["next"]["gain"]["奥术"],20)
        self.assertEqual(guide(store=[dict(name=LOGOS,slot=3,cost=1)])["next"]["cost"],1)
        self.assertNotIn("miracle", decide(sample(strategy="通用")))

    def test_priorities_and_limits(self):
        self.assertEqual(guide(round=14,level=5,coins=13,upgradeCost=9,store=[])["next"]["op"],"upgrade")
        self.assertEqual(guide(round=9,level=2,coins=0,upgradeCost=0,store=[])["next"]["op"],"upgrade")
        self.assertEqual(guide(round=5,level=2,coins=2,roster=[],active={},layers={},store=[CLOUD])["next"]["op"],"freeze")
        self.assertEqual(guide(benchFull=True)["next"]["op"],"makeSpace")
        self.assertEqual(guide(remainingSeconds=0)["next"]["op"],"wait")
        self.assertEqual(guide(remainingSeconds=5,setupPending=True)["next"]["op"],"deploy")
        self.assertEqual(guide(store=[dict(kind="operator", name=None)])["next"]["op"],"check")
        self.assertEqual(guide(store=None)["next"]["op"],"check")
        self.assertEqual(guide(round=13,level=5,layers={M:221,I:50},store=["可露希尔","艾雅法拉"])["next"]["name"],"可露希尔")
        self.assertEqual(decide_miracle(sample(round=11),dict(CALM,verdict="高危"))["next"]["op"],"defend")

    def test_live_uses_observation_and_isolates_next_round(self):
        s = sample(round=14)
        obs = {k:s[k] for k in ["round","life","level","coins","store","active","layers","free"]}
        obs.update(board=[u for u in s["roster"] if u["pos"]],
                   bench=[u for u in s["roster"] if not u["pos"]])
        for u in obs["board"]+obs["bench"]:
            u.pop("uid")
        result = integrate(obs,dict(s,layers={M:1},free=0))
        self.assertEqual(result["model"],"联机终极")
        guide = result["decision"]["miracle"]
        self.assertEqual(guide["freeRate"],1)
        self.assertEqual(guide["next"]["name"],LOGOS)
        self.assertEqual(result["nextIfUnchanged"]["miracle"]["next"]["op"],"check")

    def test_cloud_and_support_directions(self):
        team=[dict(uid=j,name=n,pos=[j+2,3]) for j,n in enumerate(("渡桥",CLOUD,"佩佩"))]
        out=guide(roster=team,round=7,level=2,layers={M:26},active={M:2},store=[])
        self.assertEqual(len(out["formation"]),2)
        self.assertTrue(all("朝右" in item for item in out["formation"]))

    def test_milestones_and_pending(self):
        roster=[dict(name="可露希尔",elite=True,pos=[2,3]),dict(name="可露希尔",pos=[3,3])]
        a=guide(roster=roster,round=13,level=5,hires=8,layers={M:195,I:59,V:56},store=["可露希尔","锡人"])
        self.assertEqual(a["investorMultiplier"],2)
        self.assertEqual([v["gap"] for v in a["milestones"]],[0,5,133])
        self.assertEqual(a["milestones"][2]["perRound"],67)
        self.assertEqual(a["closure"],dict(perHire=6,cap=48,pending=48,neededHires=7))
        self.assertNotIn(a["next"].get("name"),("可露希尔","锡人"))
        self.assertIsNone(guide(roster=roster)["closure"]["pending"])
        self.assertEqual(guide(store=[LOGOS],upgradeReserve=6,coins=7)["next"]["op"],"hold")
        self.assertEqual(guide(store=None)["next"]["op"],"check")
        self.assertEqual(guide(remainingSeconds=0,roster=[],banned=[CLOUD],layers={})["next"]["op"],"wait")

    def test_reference_matching(self):
        entry = dict(config=SCENARIOS["本局BP"], name="测试", n=12, rows=[[8,0,3,10,0,0,0]]*15)
        with patch("stronghold.strategy.miracle.references",return_value=[entry]):
            self.assertEqual(guide(bans=BASE["bans"][::-1])["reference"]["mean"][M],8)
            self.assertIsNone(guide(others={CLOUD:1})["reference"])
            self.assertIsNone(guide(mode="个人20")["reference"])
            self.assertIsNone(guide(bans=[])["reference"])
            self.assertIsNone(guide(protocol=COPY)["reference"])

    def test_prioritize_vision_and_terminal(self):
        self.assertEqual(guide(store=["锏",LOGOS],coins=3)["next"]["name"],LOGOS)
        team=[dict(name=LOGOS,pos=None)]
        ret=guide(roster=team,active={M:2,I:3},layers={M:340,I:107,V:479},store=[LOGOS,"空弦"])
        self.assertEqual((ret["next"]["name"],ret["next"]["cost"]),("空弦",1))
        self.assertEqual(guide(store=["锏",EYJA],roster=[],coins=17)["next"]["name"],EYJA)
        self.assertEqual(guide(remainingSeconds=3,roster=[dict(name=EYJA,pos=None)])["next"]["op"],"deploy")

    def test_reactivate_and_upgrade_reserve(self):
        team = [dict(name="锡人",pos=None),dict(name="山",pos=None),dict(name=CLOUD,pos=None)]
        a = guide(roster=team,active={},store=["老鲤","锡人",LOGOS,CLOUD,"复奏"])
        self.assertEqual(a["next"]["name"],"复奏")
        self.assertEqual(a["freeRate"],0)
        a = guide(roster=team,active={M:2},store=["老鲤","锡人",LOGOS])
        self.assertEqual(a["next"]["name"],"老鲤")
        self.assertEqual(a["investorMultiplier"],1)
        a = guide(round=14,level=5,coins=9,upgradeReserve=9,upgradeCost=9,store=[])
        self.assertEqual(a["next"]["op"],"upgrade")


class Simulation(unittest.TestCase):
    def test_layers_by_timing(self):
        for r,expected in [(4,3),(5,6),(6,6),(11,6)]:
            bucket=Counter()
            event_layers({CLOUD:[1],"华法琳":[1],"空弦":[1],"青枳":[1]},Counter(),
                         {M:2,I:0,V:0},Counter(),r,0,0,Random(18),dict(intensity=1.2),bucket)
            self.assertEqual(bucket[CLOUD],expected)
            self.assertEqual(bucket["华法琳"],cast_windows(r))
            self.assertEqual(bucket["空弦"]+bucket["青枳"],0)
        # 只有一条已激活的奇迹才可以获得身前/身后收益
        for count in (1,2):
            a=Run(Pools(SCENARIOS['本局BP']),SCENARIOS['本局BP'],13)
            a.members[M]=count
            a.team={CLOUD:[1],"青枳":[1],"空弦":[2]}
            a.play()
            self.assertEqual(a.rows[0][2],9 if count==2 else 0)

    def test_entry_and_support_cap(self):
        team=support_field(Counter({CLOUD:3,"青枳":2,"空弦":2,"帕拉斯":2,"佩佩":2,
                           "华法琳":1,"Mon3tr":2,"可露希尔":3}),12,185,60,0,6)
        self.assertLessEqual(sum(map(len,team.values())),8)
        self.assertLessEqual(sum(len(team.get(k,())) for k in ("佩佩","华法琳","青枳","空弦","帕拉斯")),4)
        for key in ("本局BP","开放助力","旧版对照","只改R5二次开技能"):
            c=SCENARIOS[key]
            a=Run(Pools(c),c,34).play()
            self.assertEqual(sum(a.gains.values()),a.rows[14][2])
            self.assertEqual(a.entry15[0],a.rows[14][2])
            self.assertGreaterEqual(a.entry15[0],a.rows[13][0])

    def test_opening_simulation(self):
        for cfg in ({"protocol":"阿米娅"},{},{"protocol":COPY,"replayFund":True}):
            with self.assertRaises(ValueError):
                experiment(1,10,{"禁用":cfg})
        cfg=SCENARIOS["小贾斯汀·复用实战指令"]
        a=Run(Pools(cfg),cfg,17).play()
        self.assertEqual(a.grants,{1:5,6:3,9:1,10:3,13:1,14:5})
        self.assertEqual(a.budgets[9],(5,11,9))
        self.assertEqual(a.budgets[1],(2,0,7))
        self.assertEqual([budget[1] for budget in a.budgets],[row[10] for row in ROWS.values()])
        cfg=SCENARIOS["本局BP"]
        for k in range(12):
            a=Run(Pools(cfg),cfg,k).play()
            self.assertTrue(all(1<=v<=6 for v in a.grants.values()))
            self.assertEqual(list(a.grants),[1]+[r+v for r,v in a.grants.items() if r+v<=14])
        for protocol in (PROMOTE,COPY):
            cfg=SCENARIOS[protocol+"·本局BP"]
            a=Run(Pools(cfg),cfg,9).play()
            self.assertFalse(a.grants)
            self.assertEqual(a.budgets[1],(2,4,3))
            self.assertEqual(a.budgets[9],(5,11,6))
            b=Run(Pools(cfg),cfg,8)
            b.r=4
            with patch.object(b.pools,"draw",return_value=[]):
                for j in range(1,6):
                    b.gain(CLOUD)
                    self.assertEqual(b.own[CLOUD],j)
                    self.assertEqual(b.members[M],1)
                    self.assertEqual(b.extra_cloud,2 if protocol==PROMOTE else (3 if j>=3 else 0))
            self.assertEqual(b.command_at,4)

    def test_offline_outputs(self):
        data=experiment(15,33,{"测试</script>":SCENARIOS["本局BP"]})
        with TemporaryDirectory() as tmp:
            dest=Path(tmp)
            export(data,dest)
            self.assertEqual(data,json.loads((dest/"模拟结果.json").read_bytes()))
            self.assertEqual(len(json.loads((dest/"同BP期望.json").read_bytes())[0]["rows"]),15)
            page=(dest/"奇迹叠层对照.html").read_text(encoding="utf8")
            self.assertNotIn("测试</script>",page)
            self.assertNotIn("__MIRACLE_DATA__",page)
            for f in dest.glob("*.csv"):
                with f.open(encoding="utf-8-sig",newline="") as fh:
                    rows=list(csv.reader(fh))
                self.assertGreater(len(rows),1)
                self.assertTrue(all(len(r)==len(rows[0]) for r in rows))

    def test_shop_counts(self):
        pools=Pools(SCENARIOS['本局BP'])
        rng=Random(17)
        counts={n:k for n,k in pools.left.items()}
        counts[CLOUD]-=1
        self.assertEqual(pools.draw(rng,counts,2,True),[CLOUD])
        self.assertFalse(pools.draw(rng,counts,2,True,held=[CLOUD]))
        p=pools.shop.quote(CLOUD,level=2)["chance"]
        freq=sum(CLOUD in pools.draw(rng,{},2) for j in range(6000))/6000
        self.assertLess(abs(p-freq),.02)
        for _ in range(100):
            self.assertTrue(any(pools.shop.cards[n].tier==5 for n in pools.draw(rng,{},5,True)))

    def test_assist_investor(self):
        for field,gain in [({},0),({"安哲拉":[1,1]},0),({"安哲拉":[1],"野鬃":[1]},2),
                           ({"安哲拉":[1],"野鬃":[1],"白铁":[1]},4)]:
            layers = dict.fromkeys([M,H,I,V,"灵巧","奥术"],0)
            event_layers(dict(field,可露希尔=[2,1]),{}, {M:2,I:3,V:0},layers,13,10,0,Random(1),{})
            self.assertEqual((layers[M],layers[I]), (gain,48+gain))

    def test_vision_reactivation(self):
        a=Run(Pools(SCENARIOS["本局BP"]),{},SEED_FOR_TEST)
        a.cash=7-1
        a.claimed=31
        a.layers[V]=479
        a.members[V]=1
        a.gain("空弦")
        self.assertEqual(a.cash,38)
        a.vision()
        self.assertEqual(a.cash,38)

    def test_seed_and_histograms(self):
        cfg={"实战":SCENARIOS["本局BP"]}
        data=experiment(60,SEED_FOR_TEST,cfg)
        self.assertEqual(data,experiment(60,SEED_FOR_TEST,cfg))
        s=data["results"]["实战"]
        for j,k in enumerate(("100","200","328")):
            v=s["first"][k]
            self.assertEqual(sum(v["byRound"])+v["missed"],s["n"])
            self.assertLessEqual(sum(v["openingByRound"]),v["reached"])
            for r,row in enumerate(s["rounds"]):
                self.assertAlmostEqual(sum(v["byRound"][:r+1])/s["n"],row["p"+k],places=4)
                self.assertGreaterEqual(row["p100"],row["p200"])
                self.assertGreaterEqual(row["p200"],row["p328"])
        self.assertEqual(sum(x["n"] for k,x in s["groups"].items() if "拿云迹" in k),s["n"])

    def test_first_round_includes_misses(self):
        cfg=SCENARIOS["云迹禁用"]
        pool=Pools(cfg)
        runs=[Run(pool,cfg,x).play() for x in range(18)]
        for a in runs:
            self.assertIsNone(a.first)
            self.assertGreaterEqual(a.cash,0)
            self.assertTrue(all(0<=k<=pool.left[n] for n,k in a.own.items()))
        s=group_stats(runs)["first"]["328"]
        self.assertEqual(s["missed"],18)
        self.assertIsNone(s["median"])


SEED_FOR_TEST=27
if __name__=="__main__":
    unittest.main()
