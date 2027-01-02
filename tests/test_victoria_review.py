"""洛洛维中期的商店与排阵回归。内存中的局面不依赖 gitignore 下的录像和回执。"""
import unittest
from copy import deepcopy

from stronghold.autonomous.controller import choose, placement, readiness
from stronghold.autonomous.decision import local_order
from stronghold.autonomous.game_state import GameState
from stronghold.core.board import Board, RULES
from stronghold.live.batch_resume import can_track_gear, rebuild_state
from stronghold.market.economy import priorities
from stronghold.market.offer_value import gear_score
from stronghold.market.promotion import reward_choice
from stronghold.market.roll_policy import confirmed, prepare, purchase_state
from stronghold.market.sale_value import sale_values
from stronghold.replay.shop_review import _frames
from stronghold.strategy import victoria as v
from stronghold.strategy.end_turn import formation_plan
from stronghold.strategy.miracle import market
from stronghold.strategy.move_plan import shortest
from stronghold.strategy.ratings import Ratings, activated, counts
from tests.test_autonomous import double, initial, unit, view
from tests.test_victoria import scene, decide, CALM

LAP = "拉普兰德"
GREY = "承曦格雷伊"
SHOP8 = "维式重锤 维伊 卡达 华法琳 截云 摆渡人"
SHOP10 = "虹彩活血饮料 云迹 山 哈洛德 水灯心 吉星"
BANS = "阿戈尔 伊比利亚 萨尔贡 莱塔尼亚 卡西米尔 精准 迅捷 远见 不屈 奥术".split()


def recorded(round_no):
    s = initial(round=round_no, level=4, map="m05", types=["元素","持续"], bans=BANS,
                custom={v.M: 5}, protocol="洛洛", openingProtocol="洛洛", life=25,
                extras={"3":["enemyeffect_14_4"],"4":["enemyeffect_14_4"]},
                frozen=False, coins=2, hires=2, upgradeCost=11, victoriaPurchases=2,
                seen={"5":["enemy_1267_nhpbr","enemy_1267_nhpbr_2","enemy_1270_nhstlk"]},
                layers={"灵巧":40,"奇迹":18,v.VI:4,"谢拉格":4,"叙拉古":3})
    roster = [unit("镜匠",1,pos=[2,1]),unit(LAP,2,pos=[5,4],facing="下"),
              unit("陨星",3,pos=[4,3],facing="下"),unit("霜叶",4,1)]
    if round_no == 8:
        roster += [unit("卡达",5,pos=[3,1]),unit("云迹",6,pos=[5,3],facing="下"),
                   unit("复奏",7,pos=[3,2]),unit("卡达",8,pos=[3,3]),unit("哈洛德",9,pos=[2,2]),
                   unit(v.STAINLESS,10,10),unit(GREY,11,9)]
    else:
        s.update(coins=5,life=18,hires=3,upgradeCost=9,victoriaPurchases=3,victoriaPending=1,
                 coinSlots=[dict(slot=4,value=1)],inventory=["随身身份牌"],gearHeld={"精准狙击镜":1})
        s["layers"].update(灵巧=59,奇迹=29,叙拉古=0)
        roster += [unit("复奏",7,9),unit("哈洛德",9,pos=[2,2]),unit(v.STAINLESS,10,6,facing="下"),
                   unit("华法琳",12,10,facing="上"),unit("卡达",8,pos=[3,3],elite=True,copies=3),
                   unit(v.M,13,pos=[2,3],equipment=["精准狙击镜★"]),unit(v.J,15,8),
                   unit("云迹",6,pos=[5,3],facing="下",elite=True,copies=3),unit(v.S,16,7)]
    s.update(roster=roster,active=activated(counts(roster)))
    s["store"]=view(s,(SHOP8 if round_no==8 else SHOP10).split())["store"]
    return s


def frames(s):
    f=view(s,[],upgradeCost=s["upgradeCost"],coinSlots=s.get("coinSlots",[]))
    f["store"]=s["store"]
    return double(f)


def paid(s, action):
    goods=deepcopy(s["store"])
    goods[action["slot"]-1]=dict(slot=action["slot"],kind="empty")
    return dict(coins=s["coins"]-action["cost"],store=goods)


class VictoriaMidgame(unittest.TestCase):
    def test_cash_merge_both_engines_and_lock_after_real_choice(self):
        for uid in (5,8):
            s=recorded(8)
            game=GameState.start(s)
            game.turn["dry"]=2
            plan=prepare(s,local_order(s,game.turn))
            old_path=confirmed(plan,*frames(s),0)
            decision=choose(game,frames(s))
            for card in (old_path,decision.action):
                self.assertEqual((card["op"], card["name"], card["cost"]),("buy","卡达",2))
                self.assertEqual(card["promotion"]["tier"],5)
                self.assertNotIn("spaceSale",card)
            card=decision.payload["card"]
            result=reward_choice(plan,card,["迷迭香","老鲤",v.M],survivor_uid=uid)
            self.assertEqual(result["name"],v.M)
            post=paid(s,card)
            missing=dict(name=v.M,before=[1,9,10],slot=8)
            self.assertIsNone(rebuild_state(s,plan,card,post,reward=missing,standalone=True))
            new,_=rebuild_state(s,plan,card,post,reward=dict(missing,mergeProof=[uid,uid]),standalone=True)
            game.issue(decision.action)
            game.commit(dict(revision=0,op="buy",verified=True,state=new,reward=v.M,mergeProof=[uid,uid]))
            self.assertIn(GREY,[u["name"] for u in new["roster"]])
            self.assertEqual(new["coins"],0)
            follow=choose(game,frames(new)).action
            self.assertEqual((follow["op"],follow["slot"],follow["name"]),("freeze",4,"华法琳"))

    def test_reserve_reprices_body_not_gift_or_duplicate(self):
        def quote(s,crowd):
            q=Ratings(s,dict(CALM,enemyMix=dict(crowd=crowd)))
            return {r["name"]:r for r in sale_values(q)["rows"]}
        s=recorded(8)
        dense,light=quote(s,.65),quote(s,0)
        self.assertGreater(dense[GREY]["use"],dense["霜叶"]["use"])
        self.assertGreater(dense[GREY]["use"],light[GREY]["use"])
        self.assertFalse(dense[GREY]["keep"])
        self.assertTrue(dense[v.STAINLESS]["keep"])
        s["roster"][-1]["benchOnly"]=True
        self.assertLess(quote(s,.65)[GREY]["use"],dense[GREY]["use"])

    def test_three_independent_windows_and_actual_deployment(self):
        s=recorded(10)
        for cash,slot in ((5,5),(4,3),(3,2)):
            z=deepcopy(s)
            z["coins"]=cash
            if cash!=5:
                goods=["-"]*6
                goods[slot-1]=v.W
                if cash==3:
                    goods[2]="Miss.Christine"
                z["store"]=view(z,goods)["store"]
            a=choose(GameState.start(z),frames(z)).action
            self.assertEqual((a["op"],a["name"],a["slot"],a["cost"]),("buy",v.W,slot,3))
            self.assertEqual(a["soloSwap"]["outUid"],2)
            self.assertNotIn("spaceSale",a)
        q=Ratings(s,CALM)
        self.assertIn(v.W,priorities(s,market(s),q)[0])
        game=GameState.start(s)
        plan=prepare(s,local_order(s,game.turn))
        c=choose(game,frames(s))
        new,_=purchase_state(s,plan,c.payload["card"],paid(s,c.action),slot=2)
        game.issue(c.action)
        game.commit(dict(revision=0,op="buy",verified=True,state=new))
        self.assertEqual(new["coins"],2)
        self.assertEqual(new["layers"],s["layers"])
        self.assertEqual(new["roster"][:-1],s["roster"])
        self.assertTrue(Ratings(new,CALM).next_copy(LAP).get("excluded"))
        self.assertEqual(choose(game,frames(new)).action["op"],"close")
        a=placement(new)
        self.assertEqual(a.action["op"],"place")
        f=a.payload["formation"]
        self.assertTrue(f["victoria"]["agile"] and f["victoria"]["hit"])
        self.assertFalse(f["victoria"]["sharing"])
        self.assertEqual(f["victoria"]["wearers"],1)
        self.assertEqual(f["victoria"]["jessica"][0]["gain"],{v.VI:2,v.GUARD:2})
        self.assertIn(dict(uid=16,target=15,gain={v.VI:2,v.GUARD:2}),f["copyLayers"])
        self.assertNotIn(LAP,[a[1] for a in f["units"]])
        self.assertIn(v.W,[a[1] for a in f["units"]])
        self.assertTrue(all(a[2] for a in f["contacts"].values()))
        self.assertFalse(f.get("backlineFirst") or f.get("unblocked"))
        self.assertFalse(f["laneSupport"]["ground"]["unhealedFront"])
        self.assertEqual(readiness(new,f).action["category"],"equipment")
        active={u["uid"]:u["name"] for u in new["roster"] if u.get("pos")}
        for step in f["steps"]:
            if step["op"]=="replace":
                del active[step["other"]]
            if step["op"] in ("replace","deploy"):
                active[step["uid"]]=step["name"]
            if step["op"]=="bench":
                del active[step["uid"]]
            self.assertLessEqual(len(set(active.values()) & {LAP,v.W}),1)
        self.assertEqual(set(active),{a[0] for a in f["units"]})

    def test_no_unproven_solo_switch(self):
        for k,flag in (("keep",True),("fixed",True),("elite",True),("primary",True),
                       ("equipment",[v.HAMMER]),("extraBond","坚守")):
            s=recorded(10)
            s["roster"][1][k]=flag
            self.assertTrue(Ratings(s,CALM).next_copy(v.W).get("excluded"),k)
        s=recorded(10)
        self.assertTrue(Ratings(dict(s,benchFull=True),CALM).next_copy(v.W).get("excluded"))
        self.assertTrue(Ratings(dict(s,avoidTiles=list(Board("m05").grid)),CALM).next_copy(v.W).get("excluded"))
        self.assertTrue(Ratings(s,CALM).next_copy("地灵").get("excluded"))
        s["roster"]=[s["roster"][1],s["roster"][9]]
        s["active"]=activated(counts(s["roster"]))
        self.assertTrue(Ratings(s,CALM).next_copy(v.W).get("excluded"))
        # 整备独行不占上场名额，但仍要保留唯一前排。
        s=recorded(10)
        s["roster"][1].update(pos=None,slot=2)
        s["active"]=activated(counts(s["roster"]))
        self.assertFalse(Ratings(s,CALM).next_copy(v.W)["soloSwap"]["field"])

    def test_full_board_solo_handoff_uses_only_a_disposable_slot(self):
        s=recorded(10)
        # 满编且只剩两名前排。独行接班必须由整备位补回原阻挡。
        s["roster"][0]["name"]="卡达"
        reserve=next(u for u in s["roster"] if u["name"]=="复奏")
        reserve.update(pos=[3,2])
        reserve.pop("slot")
        s["active"]=activated(counts(s["roster"]))
        original=deepcopy(s)
        swap=Ratings(s,CALM).next_copy(v.W)["soloSwap"]
        self.assertEqual((swap["outUid"],swap["guard"],swap["guardPos"]),(2,v.J,[5,4]))
        self.assertNotIn(swap["extraOut"],{v.M,"哈洛德","云迹",LAP})
        self.assertEqual(s,original)
        for u in s["roster"]:
            if u.get("pos") and u["name"]!=LAP:
                u["keep"]=True
        self.assertTrue(Ratings(s,CALM).next_copy(v.W).get("excluded"))
        # 旧独行已经撤下，八人满场时仍需有可替换的普通过渡位。
        s=original
        s["roster"][1].update(pos=None,slot=2)
        s["roster"][3].update(pos=[5,4])
        s["roster"][3].pop("slot")
        s["active"]=activated(counts(s["roster"]))
        plan=Ratings(s,CALM).next_copy(v.W)["soloSwap"]
        self.assertFalse(plan["field"])
        self.assertNotIn(plan["extraOut"],{v.M,"哈洛德","云迹",LAP})

    def test_no_two_solos_even_mid_move_or_on_an_underfilled_board(self):
        a=unit(LAP,1,pos=[5,4])
        b=unit(v.W,2)
        c=unit(v.J,3,slot=2)
        moves=shortest(Board("m05"),[a,b,c],[dict(b,pos=[2,4]),dict(c,pos=[5,4])])
        self.assertEqual(moves[0]["other"],1)
        self.assertEqual(moves[1]["uid"],2)
        s=recorded(10)
        s["roster"]=[dict(a,fixed=True),b,c,unit(v.M,4,slot=3)]
        z=formation_plan(s,width=1,passes=1)
        self.assertEqual(len(z["units"]),3)
        self.assertIn(1,{u[0] for u in z["units"]})
        self.assertNotIn(2,{u[0] for u in z["units"]})

    def test_hammer_prerequisites_and_real_receipt(self):
        base=scene("莫菲丝 白铁 镜匠 云迹",round=9,coins=9,upgradeCost=10)
        order=local_order(base,GameState.start(base).turn)
        plan=prepare(base,order)
        card=plan["table"][v.HAMMER]
        self.assertTrue(card["victoria"])
        self.assertTrue(can_track_gear(base,plan,card))
        self.assertFalse(can_track_gear(dict(base,victoriaPending=1),plan,card))
        self.assertFalse(can_track_gear(dict(base,inventory=["随身身份牌"]*RULES["maxInventory"]),plan,card))
        self.assertIsNone(rebuild_state(base,plan,card,dict(coins=9,store=[])))
        after,_=rebuild_state(base,plan,card,dict(coins=8,store=[]))
        self.assertEqual(after["layers"],base["layers"])
        self.assertEqual(v.gear_plan(after,after["roster"])[0]["name"],v.STAINLESS)
        self.assertFalse(can_track_gear(after,plan,card))
        for s in (after,dict(base,coins=1),dict(base,upgradeReserve=8),scene(),
                  dict(base,inventory=["坚守盾牌"]),dict(base,round=15)):
            self.assertFalse(gear_score(v.HAMMER,Ratings(s,CALM),[],1).get("victoria"))
        self.assertFalse(gear_score("雪祀之衣",Ratings(base,CALM),[],1).get("victoria"))
        self.assertEqual(decide(dict(base,coins=3),v.HAMMER+" "+v.J).action.get("name"),v.J)

    def test_unit_gifts_wait_for_inventory_and_never_mint_twice(self):
        s=scene("莫菲丝 白铁 镜匠 云迹",round=9,coins=9,upgradeCost=10,victoriaPurchases=2)
        p=prepare(s,local_order(s,GameState.start(s).turn))
        card=p["table"][GREY]
        new,_=purchase_state(s,p,card,dict(coins=9-card["cost"],store=[]),slot=1)
        self.assertEqual((new["victoriaPurchases"],new["victoriaPending"],new["inventory"]),(2,1,[]))
        self.assertNotIn("victoriaPending",s)
        self.assertFalse(can_track_gear(new,p,p["table"][v.HAMMER]))
        self.assertEqual(readiness(new,dict(expectedFormation=True)).action["gifts"],1)
        v.purchase(s,"凯瑟琳")
        self.assertEqual((s["victoriaPurchases"],s["victoriaPending"]),(3,2))
        v.acquisition_gift(s,"凯瑟琳")
        self.assertEqual((s["victoriaPurchases"],s["victoriaPending"]),(3,3))
        other={"protocol":"小贾斯汀","round":8}
        v.purchase(other,GREY)
        self.assertNotIn("victoriaPending",other)

    def test_priority_gear_goes_to_stainless_before_a_filler(self):
        s=scene("莫菲丝 白铁 镜匠 云迹",round=9,inventory=[v.HAMMER,"精准狙击镜",v.TONIC])
        plan=v.gear_plan(s,s["roster"])
        self.assertEqual({r["bagIndex"] for r in plan if r["forge"]},{2,3})
        self.assertNotEqual(next(r["name"] for r in plan if r["bagIndex"]==1),v.STAINLESS)

    def test_economy_item_never_prepays_or_counts_as_worn(self):
        s=recorded(8)
        s.update(round=6,level=3,coins=9,upgradeCost=10,store=[],hires=0,
                 layers={"叙拉古":3,"灵巧":19,"奇迹":4},victoriaPurchases=0)
        s["roster"]=s["roster"][:7]
        for u,pos in zip(s["roster"][:4],([5,2],[5,4],[1,1],[2,1])):
            u.pop("slot",None)
            u["pos"]=pos
        s["roster"][2]["facing"]="右"
        s["active"]=activated(counts(s["roster"]))
        d=decide(s,v.TOY)
        self.assertEqual((d.action["op"],d.action.get("name")),("buy",v.TOY))
        p=prepare(s,d.payload["order"])
        z,_=rebuild_state(s,p,d.payload["card"],dict(coins=8,store=[]))
        self.assertEqual(z["coins"],8)
        self.assertEqual(z["inventory"],[v.TOY])
        self.assertEqual(v.gear_plan(z,z["roster"]),[])
        self.assertEqual(readiness(z,dict(expectedFormation=True)).action["consume"],[v.TOY])
        for alt in (z,dict(s,coins=1),dict(s,round=15),dict(s,upgradeReserve=7)):
            self.assertNotEqual(decide(alt,v.TOY).action.get("name"),v.TOY)
        z["roster"][0]["equipment"]=["随身身份牌","盟约之币★"]
        self.assertEqual(Ratings(z,CALM).victoria["equipped"],0)
        self.assertFalse(gear_score(v.TOY,Ratings(s,CALM),[],2).get("investment"))

    def test_replay_requires_verified_pre_sale_balance(self):
        s=recorded(8)
        picture=frames(s)[0]
        picture["coins"]=3
        log=dict(first=picture,obs=deepcopy(picture))
        old=dict(name="华法琳",spaceSale=dict(uid=11))
        proof=dict(uid=11,sold=GREY,slot=9,refund=1,verified=True,forBuy="华法琳")
        a,_=_frames(s,old,log,[proof])
        self.assertEqual([f["coins"] for f in a],[2,2])
        self.assertEqual(picture["coins"],3)
        for wrong in ([],[dict(proof,uid=4)],[dict(proof,verified=False)],
                      [dict(proof,slot=1)],[dict(proof,refund=2)]):
            with self.assertRaises(ValueError):
                _frames(s,old,log,wrong)
        log["obs"]["store"][0]["name"]="盟约之币"
        with self.assertRaises(ValueError):
            _frames(s,old,log,[proof])
