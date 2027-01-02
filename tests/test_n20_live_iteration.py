"""单人 N20 闭环问题的离线回归。测试没有游戏输入权限。"""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
import numpy as np

from tests.test_autonomous import initial,unit,view
from stronghold.autonomous.game_state import GameState,Conflict,new_round
from stronghold.autonomous.controller import choose
from stronghold.autonomous.pilot_port import PilotPort
from stronghold.autonomous.scout import apply_preview
from stronghold.autonomous.decision import Decision,shop_view
from stronghold.core.board import Board
from stronghold.live.live_vision import life_value
from stronghold.live.roll_runner import RollSession
from stronghold.live.placement import Verified
from stronghold.strategy.position_guard import rear_cells


class LiveIteration(TestCase):
    def setUp(self):
        self.frame=np.zeros((720,1152,3),np.uint8)

    def test_actual_refraction_bounty_has_a_different_unit_label(self):
        from stronghold.autonomous.bounties import parse
        text = "为自身接下来两场作战添加1只深池方阵战士，将其击倒者获得1资金"
        self.assertEqual(parse(text), "enemyeffect_15_4")
        self.assertEqual(parse(text.replace("战士", "步兵")), "enemyeffect_15_4")
        for wrong in ("获得2资金", "添加2只", "方阵术士", "下场"):
            old = {"获得2资金":"获得1资金", "添加2只":"添加1只", "方阵术士":"方阵战士",
                   "下场":"接下来两场"}[wrong]
            self.assertIsNone(parse(text.replace(old, wrong)))

    def test_two_copy_ascension_and_actual_reward(self):
        from copy import deepcopy
        from stronghold.market.promotion import capacity
        from stronghold.market.roll_policy import prepare
        from stronghold.live.batch_resume import rebuild_state
        units=[("卡达",(5,1)),("折桠",(5,3)),("折桠",(2,1)),("镜匠",(7,1)),("星极",(3,1)),
               ("陨星",(5,2)),("云迹",(6,1)),("褐果",(5,4))]
        roster=[unit(n,i+1,pos=list(pos),elite=n=="卡达",facing={"星极":"上","褐果":"下"}.get(n,"右"))
                for i,(n,pos) in enumerate(units)]
        s=initial(round=5,life=22,level=2,coins=10,layers={"灵巧":7,"奇迹":4},upgradeCost=7,
                  roster=roster,scouted="confirmed",map="m05",boss="boss_12",types=["持续","折射"],
                  bans=["阿戈尔","萨尔贡","叙拉古","维多利亚","谢拉格","精准","坚守","远见","不屈","奥术"])
        cards=["盟约之币","截云","镜匠","承曦格雷伊","星极"]
        v=view(s,cards,upgradeCost=7)
        g=GameState.start(shop_view(s,v,deepcopy(v)))
        pick=choose(g,[v,deepcopy(v)])
        self.assertEqual((pick.action.get("op"),pick.action.get("name")),("buy","星极"))
        self.assertEqual(pick.action["promotion"]["ids"],[5])
        self.assertEqual(capacity(roster,"星极")["freed"],0)
        g.issue(pick.action)
        p=prepare(g.data,pick.payload["order"])
        post=view(g.data,[*cards[:-1],"-"],coins=7)
        reward=dict(name="海沫",slot=10,before=[])
        state,_=rebuild_state(g.data,p,pick.payload["card"],post,reward=reward,standalone=True)
        receipt=dict(op="buy",revision=0,state=state,verified=True,reward="海沫")
        bad=deepcopy(receipt)
        bad["state"]["roster"][-2]["copies"]=3
        with self.assertRaises(Conflict):
            g.commit(bad)
        g.commit(receipt)
        self.assertEqual(g.data["hires"],2)
        self.assertEqual(g.data["roster"][-2]["copies"],2)
        self.assertEqual(g.data["roster"][-2]["pos"],[3,1])
        self.assertEqual(g.data["roster"][-1]["name"],"海沫")

    @patch("stronghold.live.placement.in_detail",return_value=True)
    def test_range_needs_unique_direction(self,_):
        from stronghold.live.placement import range_direction
        for i,j in ((-1,0),(1,0),(-1,-1),(1,-1),(-2,-2),(-1,-2),(2,-2),(-1,-3),(-2,-3),(2,-3)):
            x,y=576+88*i,437-71*j
            self.frame[y-20:y+20,x-22:x+22]=(210,160,30)
        self.assertEqual(range_direction(self.frame,"褐果"),"下")
        self.assertIsNone(range_direction(self.frame,"星极"))
        self.frame[:]=(210,160,30)
        self.assertIsNone(range_direction(self.frame,"褐果"))

    @patch("stronghold.autonomous.scout.available",return_value=True)
    def test_scout_retry_must_match_same_wave_and_header(self,_):
        from stronghold.autonomous.scout import unchanged_panel
        v=Mock()
        v.header.return_value=initial(round=7)
        v.read_preview.return_value={"seen":["弧光锋卫"]}
        v.preview_offset.return_value=0
        run=lambda r,seen:unchanged_panel(v,self.frame,initial(round=r),(0,seen))
        self.assertTrue(run(7,["弧光锋卫"]))
        self.assertFalse(run(8,["弧光锋卫"]))
        self.assertFalse(run(7,[]))
        self.assertFalse(run(7,["镜匠"]))


    def test_life_one_needs_centered_stroke(self):
        img=self.frame
        box=(701,16,727,38)
        img[21:34,713:716]=245
        self.assertEqual(life_value(img,box,("11",.89)),1)
        self.assertIsNone(life_value(img,box,("5",.42)))
        img[21:34,713:716]=0
        img[21:34,707:710]=245
        img[21:34,718:721]=245
        self.assertEqual(life_value(img,box,("11",.96)),11)
        self.assertIsNone(life_value(img,box,("1",.93)))

    def test_refresh_requires_label_and_matching_counts(self):
        for badges,want in [(["FREE x1","FREEX1",""],(0,1)),(["FREEx2","FREEX2","FREE×2"],(0,2)),
                            (["FREEx2","FREE×1","FREE×2"],(None,None)),(["EE","","FREE×1"],(None,None))]:
            reader=Mock()
            reader.line.side_effect=[(v,.987)for v in ["刷新","EE",*badges]]
            self.assertEqual(RollSession.refresh_quote(SimpleNamespace(reader=reader),self.frame),want)

    def test_m05_reserve_is_not_a_wall_or_the_whole_lane(self):
        b=Board("m05")
        for keys in (["下"],["上"],list(b.paths)):
            self.assertEqual(rear_cells({"round":11,"life":1},b,keys),((1,1),(2,1),(3,1)))
        self.assertFalse(rear_cells({"round":11,"life":1},b,[]))
        self.assertFalse(rear_cells({"round":15,"life":1},b,b.paths))

    def test_compatible_preview_only(self):
        s=initial(round=10,level=4,map="m05",life=5)
        after=apply_preview(s,["妖怪MKII","威龙","假想敌：黑云"])
        self.assertEqual(after["seen"]["10"],["enemy_1005_yokai_2","enemy_1005_yokai_3","enemy_9009_acfort"])
        self.assertNotIn("seen",s)
        for names in (["无法识别"],["威龙","强壮囚犯"],[]):
            self.assertNotIn("seen",apply_preview(s,names))
        with self.assertRaises(Conflict):
            apply_preview(dict(s,round=14),["假想敌：胄"])

    def test_scout_is_opt_in_and_once_per_round(self):
        s=initial(round=10,level=4,life=5,coins=4,autoScout=True)
        frames=[view(s,["盟约之币","地灵","镜匠","卡达","云迹","陨星"])for _ in range(2)]
        game=GameState.start(s)
        pick=choose(game,frames)
        self.assertEqual(pick.action["op"],"scout")
        game.issue(pick.action)
        game.commit(dict(op="scout",revision=0,verified=True,round=10,seen=["威龙"]))
        self.assertNotEqual(choose(game,frames).action["op"],"scout")
        self.assertNotEqual(choose(GameState.start(dict(s,autoScout=False)),frames).action["op"],"scout")
        self.assertNotIn("scouted",new_round(game.data,dict(round=11,level=4,life=4,coins=12,actualDifficulty=20)))

    def test_scout_does_not_survive_copying_yesterdays_shop(self):
        s=initial(round=5,level=3,coins=9,autoScout=True,scouted="confirmed",
                  seen={"5":["enemy_1267_nhpbr"]})
        game=GameState.start(s)
        game.sync(dict(game.data))
        self.assertEqual(game.data["scouted"],"confirmed")
        game.sync(dict(game.data,round=6))
        self.assertNotIn("scouted",game.data)
        self.assertEqual(game.data["seen"],s["seen"])
        cards=["盟约之币","地灵","镜匠","卡达","云迹"]
        self.assertEqual(choose(game,[view(game.data,cards) for _ in range(2)]).action["op"],"scout")
        fresh=GameState.start(s)
        fresh.sync(dict(s,round=6,seen={"6":["enemy_1267_nhpbr"]}))
        self.assertEqual(fresh.data["scouted"],"confirmed")

    def test_cages_require_two_readings_and_owner(self):
        p=[[5,3],[6,1],[7,1]]
        s=initial(map="m05",round=11,level=4,roster=[unit("夜莺",pos=[2,4])])
        with self.assertRaises(Conflict):
            GameState.start(dict(s,birdcages=p,roster=[]))
        with self.assertRaises(Conflict):
            GameState.start(dict(s,birdcages=p[:2]+[[2,4]]))
        a=view(s,["盟约之币","地灵","镜匠","卡达","云迹","陨星"])
        with self.assertRaisesRegex(Conflict,"双帧"):
            shop_view(s,a,dict(a,birdcages=p))
        b=dict(a,birdcages=p)
        self.assertEqual(shop_view(s,b,dict(b))["birdcages"],p)

    @patch("stronghold.live.placement.time.sleep")
    def test_reinspect_does_not_retap_or_correct_a_different_name(self,_):
        m=Verified(SimpleNamespace(reader=Mock()),Board("m05"))
        m.open_detail=Mock(return_value=(None,self.frame))
        self.frame[335:338,10:275,0]=255
        m.frame=Mock(return_value=(None,self.frame))
        m.observe=Mock()
        m.dismiss=Mock()
        with patch("stronghold.live.placement.Vision.detail_name",
                   side_effect=[ValueError("详情姓名无法核实"),"空弦","角峰","空弦"]) as read:
            self.assertEqual(m.inspect(2,"空弦"),())
            m.open_detail.assert_called_once()
            with self.assertRaisesRegex(ValueError,"实际为角峰"):
                m.inspect(3,"空弦")
            self.assertEqual(read.call_count,3)

    @patch("stronghold.autonomous.pilot_port.time.sleep")
    @patch("stronghold.autonomous.bounties.selected",return_value=True)
    @patch("stronghold.autonomous.bounties.read_options",return_value=["a","b","c"])
    def test_slow_bounty_only_one_confirm(self,*mocks):
        with TemporaryDirectory() as folder:
            pilot=Mock(work=Path(folder))
            page={"screen":"bounty"}
            s=initial(round=3)
            shop=view(s)
            pilot.shop.scan.side_effect=[(None,v)for v in
               [page,page,page,page,{},dict(screen="shopClosed"),shop,dict(shop)]]
            choice=Decision(dict(slot=2,effect="b",targetRound=3),payload=dict(options=["a","b","c"]))
            result=PilotPort(pilot)._bounty(GameState.start(initial(round=2)),choice)
            self.assertTrue(result["verified"])
            self.assertEqual(pilot.click.call_count,2)
