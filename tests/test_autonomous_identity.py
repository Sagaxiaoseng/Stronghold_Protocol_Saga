"""同名多人、身份互换、调位计划与回执的离线测试。"""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import Mock,patch

from stronghold.autonomous.controller import choose
from stronghold.autonomous.game_state import GameState, Conflict
from stronghold.core.board import OPS
from stronghold.live.auto_place import execute
from stronghold.live.identity import identify, key, reconcile, verifiable, promoted_uid
from stronghold.live.placement import Verified,copy_reading
from stronghold.paths import LOCAL,MAA_MODELS,MAA_PACKAGES
from tests.test_autonomous import initial,unit


def detail(elite, name="仇白", gear=(), **changes):
    card=OPS[name]["unit"]["elite" if elite else "normal"]
    data=dict(name=name, equipment=list(gear), facing="右")
    data.update({k:card[k] for k in ("maxHp","atk","def")})
    return dict(data,**changes)


def copies():
    return [unit("仇白",1,pos=[4,3],elite=True),unit("仇白",2,pos=[2,2]),unit("仇白",3,slot=3)]


class Fingerprint(TestCase):
    def test_merge_only_one_original_marker_disappears(self):
        s=dict(roster=[unit("霜叶",2,pos=[2,2]),unit("霜叶",5,pos=[2,3]),unit("镜匠",8,pos=[3,3])])
        card=dict(name="霜叶",promotion=dict(field=2,ids=[2,5]))
        self.assertEqual(promoted_uid(s,card,[(2,2),(3,3)]),2)
        self.assertEqual(promoted_uid(s,card,[(2,3),(3,3)]),5)
        for marks in ([(2,2),(2,3)],[(2,3),(6,3)],[(2,3),(3,3),(3,3)],[(3,3)]):
            with self.assertRaises(ValueError):
                promoted_uid(s,card,marks)
        s["roster"][0]["equipment"]=["萨尔贡浓茶"]
        with self.assertRaises(ValueError):
            promoted_uid(s,card,[(2,3),(3,3)])

    def test_two_distinct_stats_needed(self):
        rows=copies()
        self.assertEqual(identify(rows,detail(False)),(False,()))
        self.assertEqual(identify(rows,detail(True,atk=900)),(True,()))
        for read in (detail(True,atk=900,maxHp=None), detail(True,atk=detail(False)["atk"]),
                     detail(True,"余"), detail(False,gear=["蜂鸣器"]), detail(False,equipment=None)):
            with self.subTest(read=read),self.assertRaises(ValueError):
                identify(rows,read)

    def test_no_guess_with_extra_trait_or_personal_status(self):
        for change in (dict(keep=True),dict(extraBond="炎"),dict(fixed=True),dict(sell=4),
                       dict(equipment=[{}]),dict(copies=2),dict(elite=None)):
            rows=copies()
            rows[1].update(change)
            self.assertIsNone(verifiable(rows,["仇白"]),change)

    def test_panel_level_and_module_votes(self):
        rows=copies()
        # 金仇白两项攻防均含模组，生命被增益时仍能核对。
        gold=detail(True,atk=707,maxHp=3000,panelLevel=60)
        gold["def"]=399
        self.assertTrue(identify(rows,gold)[0])
        with self.assertRaises(ValueError):
            identify(rows,dict(gold,panelLevel=1))
        with self.assertRaises(ValueError):
            identify(rows[1:],dict(name="仇白",equipment=[]))
        for name,normal,elite in (("镜匠",55,50),("蓝毒",60,55),("空弦",1,60)):
            peers=[unit(name,1),unit(name,2,elite=True)]
            for b,lv in ((False,normal),(True,elite)):
                data=detail(b,name,atk=None,maxHp=None,panelLevel=lv)
                self.assertEqual(identify(peers,data)[0],b)
                with self.assertRaises(ValueError):
                    identify(peers,dict(data,panelLevel=99))

    def test_custom_tier_is_a_read_only_hint(self):
        name="赤刃明霄陈"
        rows=[unit(name,1),unit(name,2,elite=True)]
        read=detail(True,name,atk=657,maxHp=2914,panelLevel=60)
        with self.assertRaises(ValueError):
            identify(rows,read)
        self.assertTrue(identify(verifiable(rows,[name],{name:5})[name],read)[0])
        self.assertNotIn("panelTier",rows[0])
        self.assertIsNone(verifiable(rows,[name],{name:99}))

    def test_equipment_is_a_multiset(self):
        rows=copies()[1:]
        rows[0]["equipment"]=["蜂鸣器","歌利亚头盔"]
        self.assertTrue(verifiable(rows,["仇白"]))
        self.assertEqual(identify(rows,detail(False,gear=rows[0]["equipment"][::-1])),key(rows[0]))
        with self.assertRaises(ValueError):
            identify(rows,detail(False,gear=["蜂鸣器","蜂鸣器"]))

    def test_three_reconcile_by_class_stable_uid_for_equal_copies(self):
        rows=copies()
        groups=verifiable(rows,["仇白"])
        frozen=deepcopy(rows)
        correct={(4,3):detail(True),(2,2):detail(False),3:detail(False)}
        self.assertEqual(reconcile(rows,groups,correct),(rows,[]))
        swapped={(4,3):detail(False),(2,2):detail(False),3:detail(True)}
        after,changes=reconcile(rows,groups,swapped)
        self.assertEqual(rows,frozen)
        self.assertEqual([q["uid"] for q in changes],[1,3])
        self.assertEqual(after[0]["slot"],3)
        self.assertFalse(after[0]["pos"])
        self.assertEqual(after[1],rows[1])
        self.assertEqual(after[2]["pos"],[4,3])
        self.assertNotIn("slot",after[2])
        self.assertEqual([u["elite"] for u in after],[True,False,False])

    def test_reject_partial_unmatched_and_wrong_count(self):
        rows=copies()
        proof={(4,3):detail(True),(2,2):detail(False),3:detail(False)}
        groups=verifiable(rows,["仇白"])
        for bad in ({3:detail(False)}, {**proof,3:detail(True)}, {**proof,4:detail(False)},
                    {**proof,3:detail(True),(4,3):detail(False,facing=None)}):
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                reconcile(rows,groups,bad)

    def test_equivalent_copies_do_not_exchange_on_screen(self):
        rows=copies()
        groups=verifiable(rows,["仇白"])
        read={(4,3):detail(False),(2,2):detail(True),3:detail(False)}
        result,changes=reconcile(rows,groups,read,{1:(2,2),2:(5,3),3:(4,3)})
        self.assertEqual(result[0]["pos"],[2,2])
        self.assertEqual(result[1]["slot"],3)
        self.assertEqual(result[2]["pos"],[4,3])
        self.assertTrue(any(item["equivalent"] for item in changes))
        # 改成不同装备后，宁可实际调位也不能把两份装备当成同一张。
        rows[-1]["equipment"]=["萨尔贡浓茶"]
        read[3]=detail(False,gear=["萨尔贡浓茶"])
        result,_=reconcile(rows,verifiable(rows,["仇白"]),read,{3:(4,3)})
        self.assertEqual(result[2]["slot"],3)

    def test_stationary_finisher_still_needs_identity_check(self):
        from stronghold.live.identity import deployment_checks
        roster=copies()
        self.assertEqual(deployment_checks(roster,[],{1}),["仇白"])
        self.assertEqual(deployment_checks(roster,[],{8}),[])
        self.assertEqual(deployment_checks(roster[1:],[],{2}),[])

    def test_two_verified_views_or_reject(self):
        obj=Verified(Mock(),Mock())
        obj.open_detail=Mock(return_value=(1,1))
        obj.frame=Mock(return_value=(1,1))
        obj.observe=Mock()
        obj.dismiss=Mock()
        result=detail(True)
        with patch("stronghold.live.placement.time.sleep"),patch("stronghold.live.placement.in_detail",return_value=True), \
                patch("stronghold.live.placement.copy_reading",side_effect=[ValueError("遮挡"),result,result]):
            self.assertEqual(obj.read_copy((4,3),copies()),result)
        self.assertEqual(obj.frame.call_count,2)
        obj.dismiss.assert_called_once()
        with patch("stronghold.live.placement.time.sleep"),patch("stronghold.live.placement.in_detail",return_value=True), \
                patch("stronghold.live.placement.copy_reading",side_effect=[result,detail(False)]):
            with self.assertRaisesRegex(ValueError,"两帧"):
                obj.read_copy((4,3),copies())
        obj.drag=Mock()
        obj.board.grid={(4,3):"."}
        obj.read_copy=Mock(return_value=detail(False))
        obj.groups={"仇白":copies()}
        obj.identities={(4,3):copies()[0]}
        with self.assertRaisesRegex(ValueError,"精锐或装备"):
            obj.withdraw((4,3),7,"仇白")
        obj.drag.assert_not_called()

    def test_index_follows_both_ends_of_a_swap(self):
        obj=Verified(Mock(),Mock())
        gold,normal,_=copies()
        obj.groups={"仇白":[gold,normal]}
        obj.identities={(4,3):gold,(2,2):normal}
        obj._swap_checks((4,3),(2,2))
        self.assertEqual(obj.identities[(2,2)],gold)
        obj._swap_checks((2,2),1)
        self.assertEqual(obj.identities[1],gold)
        self.assertNotIn((2,2),obj.identities)


class EndTurnIdentity(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.units=copies()[::2]
        self.app=SimpleNamespace(work=Path(tmp.name),before_input=Mock(),map_profile={})
        self.game=GameState.start(initial(round=12,level=5,coins=0,roster=self.units))
        self.game.phase="deploy"
        self.layout=dict(units=[[1,"仇白",4,3,"右"],[3,"仇白",1,2,"右"]],
                         steps=[dict(op="deploy",name="仇白",uid=3,src=None,dest=(1,2),facing="右")],
                         moves=1,flags=[],risk=["临界","临界"])
        self.app.layout_hint=self.layout
        self.mover=Mock()
        self.mover.move.side_effect=lambda src,dst,name,direction,other=None,**kw:dict(
            verified=True,unit=name,at=dst,facing=direction,swapped=other)
        for rule,options in (("Verified",dict(return_value=self.mover)),("check_view",{}),
                             ("occupied",dict(side_effect=lambda m,loc:(None,{p:p for p in loc.values()}))),
                             ("face",dict(return_value="右"))):
            ctx=patch("stronghold.live.auto_place."+rule,**options)
            ctx.start()
            self.addCleanup(ctx.stop)

    def attempt(self):
        with patch("stronghold.autonomous.controller.closing",return_value=self.layout):
            d=choose(self.game)
        self.assertEqual(d.action["op"],"place",d.action)
        self.assertEqual(d.action["checkCopies"],["仇白"])
        self.game.issue(d.action)
        return execute(self.app,self.game.data,from_shop=True,repair_turns=True,check_names=d.action["checkCopies"])

    def test_recompute_after_swapped_start_and_verify_receipt(self):
        self.mover.read_copy.side_effect=[detail(False),detail(True)]
        reply=self.attempt()
        self.assertEqual(reply["op"],"placed",reply)
        self.assertEqual(len(reply["corrected"]),2)
        self.assertGreater(self.mover.move.call_count,1)
        self.assertNotEqual(self.mover.move.call_args_list[0].args[:2],(3,(1,2)))
        final=json.loads((self.app.work/"placed_state.json").read_text(encoding="utf8"))
        receipt=dict(op="place",verified=True,revision=0,state=final,formation=self.layout)
        with self.assertRaises(Conflict):
            self.game.commit(receipt)
        with self.assertRaises(Conflict):
            self.game.commit(dict(receipt,copyProof=reply["copyProof"]))
        self.game.commit(dict(receipt,copyProof=reply["copyProof"],corrected=reply["corrected"]))
        self.assertEqual(self.game.phase,"ready")
        self.assertTrue(self.game.data["roster"][0]["elite"])
        self.assertEqual(self.game.data["roster"][0]["pos"],[4,3])

    def test_count_conflict_halts_before_first_move(self):
        self.mover.read_copy.side_effect=[detail(False),detail(False)]
        with self.assertRaisesRegex(ValueError,"数量"):
            self.attempt()
        self.mover.move.assert_not_called()
        self.mover.withdraw.assert_not_called()
        self.assertFalse((self.app.work/"placed_state.json").exists())

    def test_unobservable_group_never_opens_board(self):
        self.game.data["roster"][0]["extraBond"]="炎"
        with patch("stronghold.autonomous.controller.closing",return_value=self.layout):
            d=choose(self.game)
        self.assertEqual(d.action.get("category"),"identity")
        self.mover.click.assert_not_called()


@skipUnless(MAA_MODELS.is_dir() and MAA_PACKAGES.is_dir(),"未安装 Maa 静态识别资源")
class DetailArchive(TestCase):
    def test_two_field_frostleaf_survived_at_same_cell_after_reward(self):
        from stronghold.live.live import load_image
        from stronghold.live.promotion_receipt import survivor_at
        from stronghold.live.reward_vision import reward_state
        path=LOCAL/"实战接管"/"20261228_111249_2m1r1cks"/"记录"
        units=[unit(name,i,pos=list(pos)) for i,(name,pos) in enumerate([
            ("拉普兰德",(3,3)),("霜叶",(2,2)),("陨星",(1,2)),("镜匠",(3,2)),("霜叶",(2,3))],1)]
        s=initial(map="m04",round=3,roster=units)
        card=dict(name="霜叶",promotion=dict(field=2,ids=[2,5]))
        for stamp,screen in (("112012_165791300","shop"),("112021_186195700","reward"),
                             ("112038_349735600","shop")):
            f=path/(stamp+".jpg")
            if not f.is_file():
                self.skipTest("缺本地霜叶三连的阶段留图")
            img=load_image(f)
            self.assertEqual(reward_state(img),screen)
            if stamp.startswith("112012"):
                with self.assertRaises(ValueError):
                    survivor_at(img,s,card)
            else:
                self.assertEqual(survivor_at(img,s,card),5)

    def test_actual_tiers_modules_and_shifted_gear(self):
        from stronghold.live.live import load_image
        from stronghold.live.maa_reader import MaaReader
        cases=[
            ("20261228_142910_exnxblsu","151836_046965300","仇白",True,60,[]),
            ("20261229_024932_b1nga4sk","033349_222991000","仇白",False,1,["萨尔贡浓茶"]),
            ("20261227_053047_15qr422b","054714_721469200","镜匠",True,50,[]),
            ("20261228_124627_7yd9e5ps","132107_047609000","霜叶",True,50,[]),
            ("20261228_133439_dnjwv8ke","142150_800802900","蓝毒",True,55,["精准狙击镜","阿戈尔重刃"]),
            ("20261228_012945_eyas09go","021911_952240300","赤刃明霄陈",True,60,["精准狙击镜","源石溶剂"]),
            ("20261228_142910_exnxblsu","151634_146220900","赤刃明霄陈",False,1,[]),
            ("20261228_142910_exnxblsu","151828_072631800","赤刃明霄陈",False,1,["精准狙击镜"]),
        ]
        root=(LOCAL/"实战接管").resolve()
        with MaaReader(live=False) as reader:
            for run,stamp,name,gold,lv,gear in cases:
                with self.subTest(name=name,stamp=stamp):
                    path=root/run/"记录"/(stamp+".jpg")
                    if not path.is_file():
                        self.skipTest("未保存该对局的详情图")
                    img=load_image(path)
                    Verified(SimpleNamespace(reader=reader),None).observe(img,modal=True)
                    data=copy_reading(reader,img)
                    self.assertEqual((data["name"],data["panelLevel"],data["equipment"]),(name,lv,sorted(gear)))
                    rows=[unit(name,1,elite=not gold),unit(name,2,elite=gold,equipment=gear)]
                    peers=verifiable(rows,[name],{"赤刃明霄陈":5})[name]
                    self.assertEqual(identify(peers,data),key(rows[1]))


class AlternateCopyStarts(TestCase):
    def test_each_possible_gold_position_reaches_the_same_goal(self):
        """实录阵容，合成详情读数。覆盖四个原位和六个错位，不能据此声称实机拖动成功。"""
        from stronghold.autonomous.replay import local_state,projected_roster
        from stronghold.core.board import Board
        from stronghold.live.identity import ambiguous_moves,position
        from stronghold.strategy.move_plan import shortest
        path=LOCAL/"实战接管"/"20261228_111249_2m1r1cks"/"逐轮阵容.json"
        if not path.is_file():
            self.skipTest("缺少本机逐轮阵容")
        snapshots=json.loads(path.read_text(encoding="utf-8-sig"))
        trials=0
        for r in range(12,16):
            game=GameState.start(local_state(snapshots[str(r)]))
            game.phase="deploy"
            action=choose(game).action
            s=game.data
            groups=verifiable(s["roster"],action["checkCopies"])
            peers=groups["仇白"]
            goal={i:(x,y) for i,_,x,y,_ in action["units"]}
            for gold in peers:
                with self.subTest(round=r,gold=position(gold)):
                    readings={position(u):detail(u is gold,facing=u["facing"]) for u in peers}
                    roster,changes=reconcile(s["roster"],groups,readings,goal)
                    by_id={u["uid"]:u for u in roster}
                    target=[dict(by_id[i],pos=goal[i],facing=d) for i,_,_,_,d in action["units"]]
                    board=Board(s["map"],s.get("closed",()),s.get("opened",()))
                    steps=shortest(board,roster,target,s.get("maxBoard",8))
                    self.assertFalse(set(ambiguous_moves(roster,steps))-set(groups))
                    for step in steps:
                        if step["name"]==step.get("otherName"):
                            self.assertNotEqual(key(by_id[step["uid"]]),key(by_id[step["other"]]))
                    after,_=projected_roster(dict(s,roster=roster),dict(steps=steps,units=action["units"]))
                    trial=deepcopy(game)
                    trial.issue(action)
                    proof=[dict(at=p,reading=q) for p,q in readings.items()]
                    trial.commit(dict(op="place",revision=0,state=after,copyProof=proof,
                                      corrected=changes,verified=True))
                    self.assertEqual(trial.phase,"ready")
                    trials+=1
        self.assertEqual(trials,10)
