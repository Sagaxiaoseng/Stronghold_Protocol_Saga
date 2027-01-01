"""识别恢复的许可和否决条件。合成的图像只用于局部 OCR 接口，不操作游戏。"""
from copy import deepcopy
from unittest import TestCase
from unittest.mock import Mock
from pathlib import Path

from stronghold.autonomous.recovery import consensus,stable_pair
from stronghold.autonomous.recovery_replay import Archive,_uncharged
from stronghold.autonomous.decision import shop_view
from stronghold.autonomous.game_state import Conflict,GameState
from stronghold.live.roll_runner import refine
from stronghold.live.review_resume import clean
from tests.test_autonomous import initial,view,unit,double


class RecognitionWindow(TestCase):
    def setUp(self):
        self.s=initial(coins=1)
        self.a,self.b=double(view(self.s))
        self.c=deepcopy(self.a)

    def test_no_duplicate_or_stale_read(self):
        self.assertIsNone(stable_pair([self.a,self.a]))
        self.assertIsNone(stable_pair([self.a,self.b,dict(self.c,coins=3)]))
        for key,value in (("screen","reward"),("round",2),("level",2),("remaining",7),
                          ("protocolSkill","lit"),("life",22),("frozen",True)):
            conflict=dict(self.b,**{key:value})
            with self.subTest(key=key):
                self.assertIsNone(stable_pair([self.a,conflict,self.c],expected=1))

    def test_interrupted_balance_no_fabricated_credit(self):
        self.b.update(coins=None,issues=["费用未确认"])
        pair,notes=consensus([self.a,self.b,self.c],expected=1)
        self.assertTrue(notes)
        self.assertIs(pair[0],self.a)
        self.assertIs(pair[1],self.c)
        self.assertIsNone(self.b["coins"])
        self.b.update(coins=12,issues=[])
        self.assertIsNone(stable_pair([self.a,self.b,self.c],expected=1))
        self.c["amountChecked"]=True
        self.assertTrue(consensus([self.a,self.b,self.c],expected=1)[1])
        self.assertIsNone(stable_pair([self.a,self.b,self.c],expected=12))
        self.b["coins"]=0
        self.assertIsNone(stable_pair([self.a,self.b,self.c],expected=1))
        self.b.update(coins=12,coinSlots=[dict(slot=1,value=2)])
        self.assertIsNone(stable_pair([self.a,self.b,self.c],expected=1))

    def test_two_votes_cannot_outvote_real_change(self):
        self.b["store"][1]["name"]="镜匠"
        self.assertIsNone(stable_pair([self.a,self.b,self.c]))
        self.b=deepcopy(self.a)
        self.c["coinSlots"]=[dict(slot=3,value=1)]
        self.assertIsNone(stable_pair([self.a,self.b,self.c]))
        self.b["coinSlots"]=[dict(slot=3,value=1)]
        self.assertEqual(consensus([self.a,self.b,self.c])[1],[])

    def test_different_refresh_prices_or_tokens_are_not_interchangeable(self):
        with self.assertRaises(Conflict):
            shop_view(self.s,dict(self.a,free=1),self.b)
        self.b["reconstructions"]=[dict(owner=1,pos=[4,3])]
        self.assertIsNone(stable_pair([self.a,self.b]))

    def test_marginal_name_requires_independent_strong_evidence(self):
        for v,score in ((self.a,.78),(self.b,.79),(self.c,.96)):
            v["store"][2].update(name="W",score=score)
        self.assertFalse(clean(self.b))
        self.assertIsNone(stable_pair([self.a,self.b]))
        (a,b),notes=consensus([self.a,self.b,self.c])
        self.assertTrue(notes)
        self.assertEqual(a["store"][2]["rawScore"],.79)
        self.assertEqual(self.b["store"][2]["score"],.79)
        self.assertTrue(clean(a) and clean(b))
        self.c["store"][2]["score"]=.81
        self.assertIsNone(stable_pair([self.a,self.b,self.c]))

    def test_name_recrop_does_not_overwrite_a_conflict(self):
        import numpy as np
        f=np.zeros((720,1152,3),np.uint8)
        item=self.a["store"][2]
        item["score"]=.76
        reader=Mock()
        reader.line.return_value=("镜匠",.99)
        refine(reader,f,self.a)
        self.assertEqual(item["name"],"拉普兰德")
        self.assertFalse(clean(self.a))
        reader.line.return_value=("拉普兰德",.99)
        refine(reader,f,self.a)
        self.assertTrue(clean(self.a))
        self.assertEqual(item["rawScore"],.76)

    def test_no_refund_without_full_unchanged_trace(self):
        before=deepcopy(self.c)
        original=dict(decision=dict(op="roll",cost=1),first=self.a,obs=self.b)
        end=dict(before,refreshPrice=1)
        frames=[deepcopy(self.c) for _ in range(4)]
        self.assertTrue(_uncharged(original,frames,end,0))
        for key,val in (("coins",0),("level",2),("issues",["遮挡"]),("frozen",True)):
            bad=deepcopy(frames)
            bad[1][key]=val
            self.assertFalse(_uncharged(original,bad,end,0))
        self.assertFalse(_uncharged(original,frames,dict(end,refreshPrice=0),0))
        self.assertFalse(_uncharged(original,frames[:2],end,0))
        self.assertFalse(_uncharged(dict(original,decision=dict(op="roll",cost=0)),frames,end,0))

    def test_summon_needs_two_matching_readings_and_legal_range(self):
        s=initial(roster=[unit("Mon3tr",1,pos=[2,2])],level=5,round=10)
        a,b=double(view(s,["-"]*6))
        one=[dict(owner=1,pos=[4,3])]
        a["reconstructions"]=one
        with self.assertRaises(Conflict):
            shop_view(s,a,b)
        b["reconstructions"]=deepcopy(one)
        post=shop_view(s,a,b)
        self.assertEqual(post["reconstructions"],one)
        for bad in (dict(owner=77,pos=[4,3]),dict(owner=1,pos=[7,4]),dict(owner=1,pos=[2,2])):
            with self.assertRaises(ValueError):
                shop_view(s,dict(a,reconstructions=[bad]),dict(b,reconstructions=[bad]))

    def test_receipt_or_header_cannot_change_known_summon(self):
        s=initial(roster=[unit("Mon3tr",1,pos=[2,2])],level=5,round=10,
                  reconstructions=[dict(owner=1,pos=[4,3])])
        g=GameState.start(s)
        a,b=double(view(s,["-"]*6,reconstructions=[dict(owner=1,pos=[3,2])]))
        with self.assertRaises(Conflict):
            shop_view(g.data,a,b)
        self.assertEqual(g.data["reconstructions"],s["reconstructions"])
        same=deepcopy(s)
        del same["reconstructions"]
        g.sync(same)
        self.assertEqual(g.data["reconstructions"],s["reconstructions"])
        g.issue(dict(op="freeze",revision=g.revision))
        for tokens in ([],[dict(owner=2,pos=[4,3])],[dict(owner=1,pos=[3,2])]):
            after=dict(g.data,reconstructions=tokens,frozen=True)
            with self.subTest(tokens=tokens),self.assertRaises(Conflict):
                g.commit(dict(verified=True,op="freeze",revision=g.revision,state=after))
            self.assertEqual(g.data["reconstructions"],s["reconstructions"])
        g.commit(dict(verified=True,op="freeze",revision=g.revision,state=dict(g.data,frozen=True)))
        self.assertEqual(g.phase,"deploy")


class ArchiveSafety(TestCase):
    def test_reject_future_or_unrelated_screenshot(self):
        archive=object.__new__(Archive)
        stop=dict(id="R03_test",time=5,decision=dict(op="review"))
        archive.events={stop["id"]:[dict(time=3),stop]}
        end=[5.05,"123456_555","auto","ready",0,True]
        archive.ends=[end]
        self.assertEqual(archive._terminal(stop)[0],0)
        for invalid in ([6.4,*end[1:]],[5.05,end[1],"scan",*end[3:]],[*end[:5],False]):
            archive.ends=[invalid]
            with self.assertRaises(Conflict):
                archive._terminal(stop)
        archive.ends=[end]
        archive.events[stop["id"]].append(dict(time=5.02))
        with self.assertRaises(Conflict):
            archive._terminal(stop)

    def test_supplement_cannot_feed_a_different_shop_or_change_old_state(self):
        archive=object.__new__(Archive)
        g=GameState.start(initial())
        first,obs=double(view(g.data))
        event=dict(id="a",first=first,obs=obs)
        op=dict(op="roll",cost=1)
        store=view(g.data,["盟约之币","镜匠","拉普兰德","艾丝黛尔"],coins=g.data["coins"]-1)
        archive.restored={("a",42):(*double(store),"sample.jpg")}
        raw=deepcopy(g.data)
        self.assertTrue(archive.supplement(g,event,op,[],dict(id="a",time=42))["committed"])
        self.assertIsNone(g.pending)
        self.assertEqual(g.data,raw)
        for following in (dict(id="b",time=42),dict(id="a",time=43)):
            with self.assertRaises(Conflict):
                archive.supplement(g,event,op,[],following)

    def test_reconstruction_in_real_shop_requires_matching_owner_and_capacity(self):
        from stronghold.live.live import load_image
        from stronghold.live.review_resume import missing_summon
        from stronghold.paths import LOCAL
        path=Path(LOCAL)/"实战接管"/"20261228_032408_e_qj_4pj"/"记录"/"040251_821591000.jpg"
        if not path.is_file():
            self.skipTest("未保存这张重构体商店图")
        frame=load_image(path)
        placements=[("陨星",[1,2]),("Mon3tr",[2,2]),("锡人",10),("风絮",[1,3]),("夕",[2,1]),
                    ("仇白",[3,3]),("余",[4,2]),("华法琳",[2,3]),("赤刃明霄陈",[3,2]),("风絮",9)]
        roster=[unit(n,i,slot=p) if type(p) is int else unit(n,i,pos=p)
                for i,(n,p) in enumerate(placements,1)]
        s=initial(round=10,level=5,roster=roster)
        v=view(s)
        self.assertEqual(missing_summon(frame,s,v),[dict(owner=2,pos=[4,3])])
        self.assertIsNone(missing_summon(frame,s,dict(v,remaining=1)))
        self.assertIsNone(missing_summon(frame,s,dict(v,screen="reward")))
        for i,change in ((1,dict(name="夕")),(1,dict(facing="左")),(3,dict(name="Mon3tr")),
                         (2,dict(slot=1)),(0,dict(pos=[1,1]))):
            altered=deepcopy(s)
            altered["roster"][i].update(change)
            self.assertIsNone(missing_summon(frame,altered,v))
