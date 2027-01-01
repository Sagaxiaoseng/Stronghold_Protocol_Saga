"""缩小的实战局面，测试不需要下载私人战绩或 OCR 模型。"""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from stronghold.autonomous.bounties import parse, with_extra
from stronghold.autonomous.controller import choose
from stronghold.autonomous.game_state import GameState
from stronghold.autonomous.observations import agreed_layers
from stronghold.autonomous.replay import analyze, markdown
from stronghold.live.loop_report import rounds
from stronghold.live.session_stats import summarize
from tests.test_autonomous import initial, view, unit, double


def team(*members):
    return [unit(name.rstrip("*"),i+1,slot=p if type(p) is int else None,
                 pos=None if type(p) is int else list(p),elite=name.endswith("*"))
            for i,(name,p) in enumerate(members)]


def decide(s,cards):
    return choose(GameState.start(s),double(view(s,cards))).action


def lines(path, rows):
    path.write_text("".join(json.dumps(v)+"\n" for v in rows),encoding="utf8")


class HistoricalCases(TestCase):
    def test_keep_cheap_pair_in_bench(self):
        s=initial(round=2,coins=2,hires=1,layers={"灵巧":3,"叙拉古":3},upgradeCost=4,
                  roster=team(("拉普兰德",(3,2)),("霜叶",(2,2)),("陨星",(1,2)),("镜匠",10)))
        a=decide(s,["虹彩活血饮料","霜叶","烈夏","褐果"])
        self.assertEqual((a["op"],a.get("name")),("buy","霜叶"))
        self.assertFalse(a.get("cycle"))

    def test_wind_pick_before_five(self):
        s=initial(round=5,coins=7,level=3,hires=1,upgradeCost=10,
                  layers={"灵巧":21,"叙拉古":18,"精准":8,"迅捷":6},
                  roster=team(("拉普兰德",(3,3)),("霜叶*",(2,3)),("陨星",(1,2)),("镜匠",(3,2)),
                              ("乌啾",(1,3)),("卡达",(2,2)),("空弦",(1,1)),("忍冬",10)))
        g=GameState.start(dict(s,previousRoute="炎灵巧"))
        g.sync(s)
        self.assertEqual(g.data.get("previousRoute"),"炎灵巧")
        a=decide(g.data,["灵巧涡轮手套","波登可","-","风絮","吉星"])
        self.assertEqual((a["op"],a.get("name")),("buy","风絮"))
        g.sync(dict(s,route="叙拉古迅捷"))
        self.assertNotIn("previousRoute",g.data)

    def test_terminal_on_bench_does_not_break_bond(self):
        s=initial(round=11,coins=13,level=5,hires=2,life=20,upgradeCost=12,
                  layers={"灵巧":100,"炎":176,"聚合":93,"精准":34},previousRoute="炎灵巧",
                  roster=team(("霜叶*",10),("陨星",9),("空弦",(2,1)),("风絮*",(2,3)),
                              ("仇白*",(4,3)),("截云",(2,2)),("华法琳",(3,3)),("余",(4,2)),
                              ("拜松",7),("拜松",4),("铃兰",(3,2)),("塞雷娅",(1,3))))
        a=decide(s,["一次性促销券","溯光星源","霍尔海雅","赤刃明霄陈","承曦格雷伊","陨星"])
        self.assertEqual((a["op"],a.get("name")),("buy","赤刃明霄陈"))
        self.assertFalse(a.get("spaceSale"))
        b=decide(dict(s,coins=12,hires=0),["一次性促销券","温蒂","截云","青枳","佩佩","温蒂"])
        self.assertEqual((b["op"],b.get("name")),("buy","温蒂"))

    def test_freeze_when_cannot_buy(self):
        s=initial(round=7,coins=0,level=4,life=22,upgradeCost=12,
                  layers={"灵巧":40,"投资人":4,"叙拉古":3},previousRoute="炎灵巧",
                  roster=team(("拉普兰德",(3,3)),("卡达",(2,3)),("陨星",(1,2)),("镜匠",(3,2)),
                              ("陨星",(2,1)),("卡达",(1,1)),("锡人",(1,3)),("风絮",(2,2)),
                              ("诗怀雅",9),("海沫",10),("霜叶",8)))
        a=decide(s,["蜂鸣器","仇白","忍冬","忍冬","霜叶","青枳"])
        self.assertEqual((a["op"],a.get("name")),("freeze","仇白"))


class Observations(TestCase):
    def test_exclude_temporary_and_unconfirmed(self):
        a=dict(layers={"炎":110,"灵巧":20,"精准":48,"叙拉古":4,"调和":5},temporary={"炎":10})
        b=dict(layers=dict(a["layers"],灵巧=21,聚合=12),temporary=a["temporary"])
        self.assertEqual(agreed_layers(a,b,{"精准":50}),{"炎":100,"叙拉古":4})

    def test_bounty_amount_duration_and_identity(self):
        self.assertEqual(parse("为自身接下来两场作战添加1只磨砻，将其击倒者获得1资金"),"enemyeffect_11_4")
        self.assertEqual(parse("为自身下场战斗添加1只假想敌：蚀裂，将其击倒者获得1资金"),"enemyeffect_13_7")
        self.assertEqual(parse("为自身下场作战添加1只源石虫，但不获得资金"),"enemyeffect_5_1")
        self.assertIsNone(parse("为自身接下来两场作战添加1只磨袭，将其击倒者获得1资金"))
        self.assertIsNone(parse("为自身接下来两场作战添加1只磨砻，将其击倒者获得9资金"))

    def test_bounty_phase_before_skill_and_expiry(self):
        s=initial(round=2,coins=0,hires=2,layers={"灵巧":3,"叙拉古":3},
                  roster=team(("拉普兰德",(3,3)),("霜叶",(2,2)),("陨星",(1,2)),("镜匠",(3,2)),("霜叶",(2,3))))
        g=GameState.start(s)
        g.phase="transition"
        obs=dict(screen="bounty",protocolSkill="lit",
                 bounties=["enemyeffect_20_1","enemyeffect_12_5","enemyeffect_11_4"])
        self.assertEqual(choose(g,(obs,dict(obs,bounties=[]))).action["op"],"review")
        d=choose(g,double(obs))
        self.assertEqual(d.action["op"],"bounty",d.action)
        chosen=obs["bounties"][d.action["slot"]-1]
        self.assertNotIn("extras",g.data)
        g.issue(d.action)
        g.commit(dict(verified=True,op="bounty",revision=0,effect=d.action["effect"],round=3))
        self.assertEqual(g.data["coins"],0)
        self.assertEqual(set(g.data["extras"]),{"3","4"})
        self.assertEqual(choose(g,double(obs)).action["op"],"review")
        frames=double(view(s,round=3,coins=6))
        d=choose(g,frames)
        g.issue(d.action)
        g.commit(dict(verified=True,op="arrive",revision=1,view=d.payload["view"]))
        self.assertEqual(g.phase,"shop")
        self.assertNotIn("selectedBounty",g.data)
        self.assertEqual(g.data["extras"]["4"],[chosen])

    def test_extras_not_duplicated(self):
        state=dict(extras={3:["enemyeffect_12_5"]})
        full=with_extra(state,"enemyeffect_12_5",3)
        self.assertEqual(full["extras"],{"3":["enemyeffect_12_5"],"4":["enemyeffect_12_5"]})
        self.assertNotIn("4",state["extras"])


class OfflineTests(TestCase):
    def test_old_order_and_future_action_do_not_choose_for_local(self):
        with TemporaryDirectory() as folder:
            root=Path(folder)
            (root/"计划").mkdir()
            s=initial(target="霜叶",route="伊比利亚",upgradeReserve=7)
            p=root/"计划/R01_1.json"
            p.write_text(json.dumps(dict(state=s,order=dict(weights={"拉普兰德":0}))),encoding="utf8")
            v=view(s)
            ev=dict(id="R01_1",first=v,obs=v,decision=dict(op="review"))
            lines(root/"rolls.jsonl",[ev])
            r=analyze(root)
            self.assertEqual(r["stats"]["resolved"],1)
            self.assertEqual(r["rows"][0]["new"]["name"],"拉普兰德")
            self.assertEqual(len(r["rounds"]),15)
            self.assertIn("无商店样本",markdown(json.loads(json.dumps(r))))
            ev["decision"]=dict(op="buy",slot=2,name="霜叶",cost=2,kind="unit")
            lines(root/"rolls.jsonl",[ev,dict(id="R01_1",bought="霜叶",verified=False)])
            j=analyze(root)
            self.assertEqual(j["rows"][0]["new"],r["rows"][0]["new"])
            self.assertFalse(j["transactions"]["accepted"])
            self.assertEqual(j["transactions"]["problems"][0]["name"],"霜叶")
            self.assertFalse(j["transactions"]["aligned"]["attempted"])
            ev["decision"]=dict(op="buy",slot=3,name="拉普兰德",cost=2,kind="unit")
            lines(root/"rolls.jsonl",[ev,dict(id="R01_1",bought="拉普兰德",verified=False)])
            match=analyze(root)["transactions"]["aligned"]
            self.assertEqual(match["attempted"],{"buy":1})
            self.assertFalse(match["accepted"])
            self.assertEqual(match["problems"][0]["index"],1)

    def test_one_command_spanning_two_rounds(self):
        with TemporaryDirectory() as folder:
            rec=Path(folder)/"记录"
            rec.mkdir()
            lines(rec/"start.jsonl",[[10,"solo run"]])
            lines(rec/"end.jsonl",[[9,"s","open","ready",5,True],[50,"e","solo run","ready",13,True]])
            lines(rec/"watch.jsonl",[[20,30,"solo",dict(watchedRound=1,screen="shop")],
                                     [40,50,"solo",dict(watchedRound=2,screen="result")]])
            lines(rec/"solo.jsonl",[dict(start=a,end=b,op=k,inputs=n,command="solo run")for a,b,k,n in
                                    [(10,15,"buy",7),(15,20,"ready",8),(20,30,"watch",8),
                                     (30,38,"place",12),(38,40,"ready",13),(40,50,"watch",13)]])
            result=rounds(folder,10)
            self.assertEqual([r["auto"]for r in result],[3,5])
            self.assertEqual([r["script"]for r in result],[10,10])
            self.assertEqual(result[1]["move"],8)
            self.assertEqual(summarize(folder)["bySource"]["autonomous"]["seconds"],20)
