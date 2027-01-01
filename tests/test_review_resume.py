"""中期把判断交给上层后，复用真实 Pilot 和 RollSession，输入设备用内存回执代替。"""
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock,patch

from stronghold.live.pilot import Pilot
from stronghold.live.review_resume import (advance,checkpoint,classify,double_read,refreshed,
                                           split_refresh,read_sync)
from stronghold.live.roll_runner import RollSession
from stronghold.live.session_stats import _source
from stronghold.live.trade_receipt import slots
from stronghold.market.midgame import live_order
from stronghold.market.roll_policy import prepare
from tests.test_auto_batch import view
from tests.test_yan_four import replay


def shop(s,coins,cards,**extra):
    v=view(s,cards.split(),coins=coins,frozen=False,coinSlots=[])
    for i,c in enumerate(v["store"],1):
        c["slot"]=i
    return dict(v,**extra)


def r9():
    s=replay("镜匠*@52 余@53 陨星@33 风絮@23 水灯心@22 波登可@63 水月@62 仇白@32",
             "慕斯 杰克 水灯心 云迹 哈洛德 诗怀雅 拜松 风絮",life=2,coins=9,hires=5,
             layers={"炎":14,"迅捷":12,"灵巧":18,"聚合":7,"坚守":11,"维多利亚":4})
    for u,pos in zip(s["roster"][8:],[10,9,8,7,6,5,3,2]):
        u["slot"]=pos
    w={"W":98,"伊桑":30,"波登可":0,"精准狙击镜":0,"泡泡":0,"慕斯":0,"水灯心":0,"诗怀雅":90,
       "灵巧涡轮手套":23,"凯瑟琳":28,"夏栎":20,"星极":0,"锡人":60}
    order=live_order(s,dict(weights=w,rolls=4,maxTrades=0,floor=0,high=76,low=63))
    return s,order


class Resume(unittest.TestCase):
    def setUp(self):
        mute=patch("sys.stdout",new_callable=io.StringIO)
        mute.start()
        self.addCleanup(mute.stop)
        self.s,self.o=r9()
        self.a=shop(self.s,9,"精准狙击镜 波登可 白铁 伊桑 归溟幽灵鲨 泡泡")
        self.b=shop(self.s,8,"灵巧涡轮手套 凯瑟琳 星极 诗怀雅 凯瑟琳 夏栎")
        self.c=shop(self.s,7,"定期存折 淬羽赫默 锡人 水灯心 W 伊桑")
        self.d=shop(self.s,4,"定期存折 淬羽赫默 锡人 水灯心 - 伊桑")
        self.empty=slots(self.s)
        self.p=prepare(self.s,self.o)
        self.ticket=checkpoint("R09",self.s,self.p,self.a,0,0)
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name).resolve()

    def test_eligibility_and_limits(self):
        p=dict(self.p,trades=1,retainedHires=1,orders=dict(self.o,maxTrades=3,reserve=3))
        t=checkpoint("R09",self.s,p,self.a,2,1)
        s,o=advance(t,("refresh",),self.b,self.empty)
        self.assertEqual((o["rolls"],o["maxBuys"],o["maxTrades"],o["reserve"]),(1,2,1,3))
        self.assertEqual(o["weights"]["波登可"],0)
        self.assertEqual(s["coins"],8)
        for opts in [dict(lastShop=True),dict(autoResume=False),dict(autoMidgame=False),dict(dynamicTargets=False)]:
            self.assertIsNone(checkpoint("x",self.s,dict(p,orders=dict(self.o,**opts)),self.a,0,0))
        for r in (6,14,15):
            self.assertIsNone(checkpoint("x",dict(self.s,round=r),p,self.a,0,0))
        self.assertIsNone(checkpoint("x",self.s,p,self.a,0,3))
        with self.assertRaises(ValueError):
            live_order(self.s,dict(self.o,autoResume=1))

    def test_no_charge_no_change_bad_header_or_expired(self):
        for view in (self.a,dict(self.b,coins=9),dict(self.b,round=10),dict(self.b,actualDifficulty=19),
                     dict(self.b,frozen=True),dict(self.b,screen="reward"),dict(self.b,issues=["?"]),
                     dict(self.b,remaining=1),dict(self.b,level=5)):
            with self.assertRaises(ValueError):
                advance(self.ticket,("refresh",),view,self.empty)
        with self.assertRaises(ValueError):
            advance(self.ticket,("refresh",),self.b,self.empty|{1})
        self.ticket.order["rolls"]=0
        with self.assertRaises(ValueError):
            advance(self.ticket,("refresh",),self.b,self.empty)
        self.ticket.state["remainingSeconds"]=7
        with self.assertRaisesRegex(ValueError,"时间"):
            advance(self.ticket,("refresh",),self.b,self.empty,elapsed=4)

    def test_free_and_buy_rebuild(self):
        self.ticket.order.update(free=1)
        s,o=advance(self.ticket,("refresh",),dict(self.b,coins=9),self.empty)
        self.assertEqual((s["free"],o["free"],o["rolls"]),(0,0,3))
        t=checkpoint("buy",dict(self.s,coins=7),dict(self.p,coins=7),self.c,2,0)
        s,o=advance(t,("buy",5),self.d,self.empty|{4})
        self.assertEqual((s["roster"][-1]["name"],s["roster"][-1]["slot"],s["hires"]),("W",4,6))
        self.assertEqual(o["weights"]["W"],75)
        self.assertEqual(s["active"],self.s["active"])
        self.assertNotEqual(prepare(s,o)["table"]["W"]["score"],self.p["table"]["W"]["score"])
        for v,bench in [(self.d,self.empty),(dict(self.d,coins=3),self.empty|{4}),
                        (dict(self.b,coins=4),self.empty|{4})]:
            with self.assertRaises(ValueError):
                advance(t,("buy",5),v,bench)

    def test_promotion_choice_cannot_buy_twice(self):
        from stronghold.market.promotion import capacity
        t=self.ticket
        t.shop=shop(self.s,9,"精准狙击镜 风絮 白铁 伊桑 归溟幽灵鲨 泡泡")
        ids=[u["uid"] for u in self.s["roster"] if u["name"]=="风絮"]
        card=dict(name="风絮",slot=2,cost=3,promotion=dict(capacity(self.s["roster"],"风絮"),ids=ids))
        t.reward=dict(card=card,before=sorted(self.empty-{2}),items=["-","-","-","黍","山","老鲤"])
        post=shop(self.s,6,"精准狙击镜 - 白铁 伊桑 归溟幽灵鲨 泡泡")
        after,order=advance(t,("buy",4),post,self.empty-{2}|{1})
        self.assertEqual(after["hires"],7)
        self.assertTrue(next(u for u in after["roster"] if u["name"]=="风絮")["elite"])
        self.assertEqual(after["roster"][-1]["name"],"黍")
        self.assertEqual(after["roster"][-1]["slot"],1)
        for action in (("refresh",),("buy",1)):
            with self.assertRaises(ValueError):
                advance(t,action,post,self.empty)

    def test_single_action_and_combo(self):
        self.assertEqual(classify("1084 508;w1.22;scan",6),("refresh",))
        self.assertEqual(classify("808 612;w.39;808 675;w1.24",6),("buy",5))
        self.assertIsNone(classify("state;scan;look",6))
        self.assertEqual(classify("808 612;675 675",6),("sync",))
        self.assertEqual(split_refresh("808 612;w.39;808 675;w1.24;1084 508;w1.22;scan".split(";"),6),
                         (4,("buy",5)))
        self.assertEqual(split_refresh(["1084 508","1084 508"],6),(None,None))

    def test_upgrade_and_skill(self):
        s,o=advance(self.ticket,("upgrade","9","4","9"),dict(self.a,level=5,coins=0),self.empty)
        self.assertEqual((s["level"],s["coins"]),(5,0))
        self.ticket.shop=dict(self.a,protocolSkill="lit")
        s,o=advance(self.ticket,("skill","9"),dict(self.a,coins=15),self.empty)
        self.assertTrue(s["commandUsed"])
        with self.assertRaises(ValueError):
            advance(self.ticket,("skill","9"),dict(self.a,coins=16),self.empty)

    def test_new_state_never_overrides_round(self):
        f=self.path/"state.json"
        f.write_text(json.dumps(dict(self.s,round=10)),encoding="utf8")
        with self.assertRaises(ValueError):
            read_sync(self.path,self.ticket)
        f.write_text(json.dumps(dict(self.s,hires=6)),encoding="utf8")
        s,o=read_sync(self.path,self.ticket)
        self.assertEqual((s["hires"],o["rolls"]),(6,4))
        with self.assertRaises(ValueError):
            refreshed(s,o,self.a,self.empty|{4})

    def test_double_read(self):
        session=Mock()
        session.foreground.return_value=True
        session.freeze_state.return_value=False
        session.scan.side_effect=[("A",self.a),("B",self.b)]
        with patch("stronghold.live.review_resume.geometry",return_value=self.empty):
            with self.assertRaisesRegex(ValueError,"两帧"):
                double_read(session,self.s)
        session.foreground.return_value=False
        with self.assertRaisesRegex(ValueError,"前台"):
            double_read(session,self.s)

    def pilot(self):
        p=object.__new__(Pilot)
        p.work=self.path
        p.records=self.path/"记录"
        p.records.mkdir()
        p.reader=Mock()
        p.map_profile={"map":"m04"}
        p.status=Mock(return_value={"state":"ready","inputs":0})
        p.snapshot=Mock()
        p.before_input=Mock()
        p.foreground=Mock(return_value=True)
        p.click=Mock()
        p.shop=RollSession(p.reader,p.click,p.foreground,self.path,confirm_purchase=lambda *args:True)
        p.shop.freeze_state=lambda frame:False
        p.shop.price=lambda f,d,n:d["cost"]
        p.handoff=self.ticket
        p.gear_review=False
        p.sync_after=0
        return p

    def test_actual_pilot_auto_resumes_one_manual_refresh(self):
        app=self.pilot()
        app.handoff=None
        (self.path/"plan.json").write_text(json.dumps(dict(state=self.s,order=self.o)),encoding="utf8")
        old=self.empty
        app.shop.scan=Mock(side_effect=[(old,self.a)]*2+[(old,self.b)]*4+[(old,self.c)]*2+
                           [(old|{4},self.d)]*3)
        with (patch("stronghold.live.pilot.emit"),patch("stronghold.live.pilot.time.sleep"),
              patch("stronghold.live.upgrade.guard_raw"),
              patch("stronghold.live.trade_receipt.open_slots",side_effect=lambda f,r:f),
              patch("stronghold.live.review_resume.geometry",side_effect=lambda f,s:f)):
            app.run(io.StringIO("auto\nstate\n1084 508;w1.22\nquit\n"))
        self.assertFalse((self.path/"plan.json").exists())
        self.assertEqual([(c.args[1],c.args[2]) for c in app.click.call_args_list],
                         [(1084,508),(1096,508),(803,610),(803,675)])
        starts=[json.loads(l)[1] for l in (app.records/"start.jsonl").read_text(encoding="utf8").splitlines()]
        self.assertEqual(starts,["auto","state","1084 508;w1.22","autocontinue"])
        self.assertEqual(_source(starts[-1],3),"autonomous")
        self.assertEqual(_source(starts[-2],1),"directed")
        self.assertEqual(app.handoff.state["hires"],6)
        self.assertEqual(app.handoff.order["rolls"],2)
        self.assertEqual(app.handoff.order["maxBuys"],2)

    def test_no_resume_for_reads_cancel_or_failed_click(self):
        app=self.pilot()
        app.continue_shop=Mock()
        with patch("stronghold.live.pilot.emit"),patch("stronghold.live.upgrade.guard_raw"):
            app.run(["state","look","manual","1084 508","quit"])
            app.handoff=self.ticket
            app.click.side_effect=ValueError("点击失败")
            app.run(["1084 508","quit"])
        self.assertTrue(self.ticket.invalid)
        app.continue_shop.assert_not_called()

    def test_post_score_shop_change_stops_before_input(self):
        app=self.pilot()
        app.shop.scan=Mock(side_effect=[(None,self.b)]*2+[(None,self.c)]*2)
        with patch("stronghold.live.pilot.emit"),patch("stronghold.live.review_resume.geometry",return_value=self.empty):
            app.continue_shop(("refresh",))
        self.assertIsNone(app.handoff)
        app.click.assert_not_called()

    def test_fresh_ai_state_syncs_once_without_existing_plan(self):
        app=self.pilot()
        app.handoff=None
        app.shop.run=Mock(return_value={"op":"review"})
        app.shop.latest=None
        app.shop.scan=Mock(side_effect=[(None,self.b)]*2)
        f=app.work/"state.json"
        f.write_text(json.dumps(dict(state=dict(self.s,coins=8),resumeAfter=True)),encoding="utf8")
        with (patch("stronghold.live.pilot.emit"),patch("stronghold.live.pilot.time.sleep"),
              patch("stronghold.live.upgrade.guard_raw"),patch("stronghold.live.review_resume.geometry",
                                                                  return_value=self.empty)):
            app.process("look")
            app.shop.run.assert_not_called()
            app.process("1084 508")
            app.process("1084 508")
        app.shop.run.assert_called_once()
        s,o=app.shop.run.call_args.args
        self.assertEqual(s["coins"],8)
        self.assertEqual(s["store"],self.b["store"])
        self.assertTrue(o["autoWeights"])
        self.assertFalse(o.get("lastShop"))
        with self.assertRaisesRegex(ValueError,"不能重复"):
            app.continue_shop(("sync",))

    def test_buy_refresh_takes_intermediate_receipt_before_new_shop(self):
        from stronghold.live.hire_log import tally
        app=self.pilot()
        app.handoff=checkpoint("R09",dict(self.s,coins=7),dict(self.p,coins=7),self.c,1,0)
        app.shop.run=Mock(return_value={"op":"stop"})
        app.shop.latest=None
        app.shop.scan=Mock(side_effect=[(None,self.d)]*2+[(None,dict(self.b,coins=3))]*2)
        with (patch("stronghold.live.pilot.emit"),patch("stronghold.live.pilot.time.sleep"),
              patch("stronghold.live.upgrade.guard_raw"),patch("stronghold.live.review_resume.geometry",
                                                                  return_value=self.empty|{4})):
            app.process("810 612;w.39;810 675;w1.52;1084 508")
        app.shop.run.assert_called_once()
        s,o=app.shop.run.call_args.args
        self.assertEqual((s["coins"],s["roster"][-1]["name"],o["rolls"]),(3,"W",2))
        ledger=tally(self.path,9)
        self.assertEqual((ledger["shopBuys"],ledger["scriptBuys"]),(1,0))

    def test_missing_receipt_does_not_refresh_or_buy(self):
        app=self.pilot()
        app.handoff=checkpoint("R09",dict(self.s,coins=7),dict(self.p,coins=7),self.c,1,0)
        app.shop.run=Mock()
        app.shop.scan=Mock(side_effect=[(None,self.c)]*2)
        with (patch("stronghold.live.pilot.emit"),patch("stronghold.live.pilot.time.sleep"),
              patch("stronghold.live.upgrade.guard_raw"),patch("stronghold.live.review_resume.geometry",
                                                                  return_value=self.empty)):
            app.process("810 612;w.39;810 675;w1.52;1084 508")
        self.assertEqual(app.click.call_count,2)
        app.shop.run.assert_not_called()
        self.assertTrue(app.handoff.invalid)

    def test_replay_does_not_count_a_changed_choice_or_tail(self):
        from stronghold.live.review_replay import match
        item=dict(name="W",kind="unit",slot=5,cost=3,op="buy")
        args=("810 612;w.39;810 675;w1.52;1084 508;scan",3,self.c,dict(self.b,coins=3),self.empty,
              self.empty|{4},3,False)
        self.assertEqual(match(item,*args),2)
        for wrong in (dict(slot=3),dict(cost=2),dict(name="锡人"),dict(cycle=True),dict(op="roll")):
            self.assertEqual(match(dict(item,**wrong),*args),0)
