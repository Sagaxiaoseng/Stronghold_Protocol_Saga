"""洛洛维的 BP、商店、回执和排阵。双帧均为内存夹具，不会操作游戏。"""
import unittest
from copy import deepcopy

from tests.test_autonomous import view, double, initial, unit
from stronghold.autonomous.controller import choose, opening_plan
from stronghold.autonomous.game_state import GameState, lock_matches, new_round
from stronghold.autonomous.decision import local_order
from stronghold.strategy import victoria as v
from stronghold.strategy.ratings import Ratings, activated, counts
from stronghold.market.economy import evaluate
from stronghold.market.roll_policy import prepare, purchase_state
from stronghold.live.batch_resume import can_track_gear, rebuild_state
from stronghold.strategy.end_turn import formation_plan
from stronghold.market.offer_value import gear_score
from stronghold.core.board import Board, planner, reach
from stronghold.combat.boss_position import hitbox

CALM=dict(verdict="临界",mass={})
OPEN="慕斯 陨星 镜匠 霜叶 云迹"
FINAL="莫菲丝★ 涤火杰西卡★ 塞雷娅 白铁 华法琳 慕斯 水灯心★ 凯瑟琳"


def scene(names=OPEN,wear=0,**fields):
    s=initial(protocol="洛洛",life=20,round=8,level=4,coins=10,bans=[],
              custom={"莫菲丝":5},upgradeCost=4)
    s.update(fields)
    board=Board(s["map"])
    available=[p for p,x in board.grid.items() if x!="_"]
    for i,n in enumerate(names.split(),1):
        u=unit(n.rstrip("★"),uid=i,slot=i-8,elite=n.endswith("★"),
               equipment=["维式重锤★"] if i<=wear else [])
        if i<=8:
            p=next(p for p in available if board.legal(u,p))
            u["pos"]=list(p)
            del u["slot"]
            available.remove(p)
        s["roster"].append(u)
    s["active"]=activated(counts(s["roster"]))
    return s


def decide(s,items=""):
    rule=planner.DB["staticRules"]["shop"][planner.SOLO][s["level"]-1]
    cards=items.split()
    missing=rule["charChessCount"]+rule["itemCount"]-len(cards)
    return choose(GameState.start(s),double(view(s,cards+["-"]*missing,
                                                  upgradeCost=s["upgradeCost"])))


class VictoriaTests(unittest.TestCase):
    def test_bp_and_protocol(self):
        a=opening_plan(dict(bans=[],protocol="洛洛")).action
        self.assertEqual(a["custom"][v.M],5)
        self.assertTrue(a["victoria"]["viable"])
        self.assertEqual(a["routes"][0]["name"],v.ROUTE)
        bad=opening_plan(dict(bans=[],banned=[v.J],protocol="洛洛")).action
        self.assertFalse(bad["victoria"]["viable"])
        self.assertFalse(v.enabled(dict(protocol="小贾斯汀",route=v.ROUTE)))
        self.assertFalse(v.enabled(dict(protocol="洛洛",route="关闭")))
        self.assertTrue(v.enabled(dict(openingProtocol="自发制造",protocol="其他")))
        self.assertIsNone(Ratings(scene(protocol="小贾斯汀"),CALM).victoria)

    def test_copies_and_triple(self):
        first=Ratings(scene(),CALM).next_copy(v.J)
        second=Ratings(scene("涤火杰西卡 慕斯"),CALM).next_copy(v.J)
        third=Ratings(scene("涤火杰西卡 涤火杰西卡"),CALM).next_copy(v.J)
        fourth=Ratings(scene("涤火杰西卡★ 慕斯"),CALM).next_copy(v.J)
        self.assertGreater(first["buyScore"],second["buyScore"])
        self.assertGreater(third["buyScore"],second["buyScore"])
        self.assertLess(fourth["buyScore"],40)
        q=Ratings(scene("涤火杰西卡 慕斯 凯瑟琳"),CALM)
        self.assertGreater(q.next_copy("塞雷娅")["buyScore"],90)
        self.assertEqual(q.next_copy(v.M)["lineup"]["role"],"输出核心")
        e=evaluate(scene(eliteChoices=[v.S,v.M,"夜莺"]),CALM)
        self.assertEqual(e["next"]["name"],v.M)

    def test_equipment_and_filled_hands(self):
        a=scene(FINAL,7)
        q=Ratings(a,CALM)
        shield=gear_score("坚守盾牌",q,[],1)
        self.assertGreater(shield["buyScore"],75)
        a["inventory"]=[v.KNIFE]
        q=Ratings(a,CALM)
        self.assertLess(gear_score("坚守盾牌",q,[],1)["buyScore"],50)
        self.assertGreater(gear_score(v.KNIFE,q,[],2)["buyScore"],90)
        a["inventory"].append("伊比利亚骨刺刀★")
        self.assertFalse(gear_score(v.KNIFE,Ratings(a,CALM),[],2).get("lockGear"))

    def test_distribute_forge_and_no_virtual_layers(self):
        s=scene(FINAL,0,round=14,inventory=[v.KNIFE,"坚守盾牌","聚合急救箱"])
        before=deepcopy(s)
        plan=v.gear_plan(s,s["roster"])
        self.assertEqual(plan[0]["name"],v.STAINLESS)
        self.assertTrue(plan[0]["forge"])
        self.assertEqual(len({x["uid"] for x in plan}),3)
        self.assertEqual(s,before)
        s["round"]=15
        self.assertEqual(v.gear_plan(s,s["roster"])[0]["name"],v.M)
        self.assertEqual(Ratings(s,CALM).victoria["equipped"],0)

    def test_gift_and_receipt(self):
        a=scene(victoriaPurchases=2,hires=3)
        p=prepare(a,local_order(a,GameState.start(a).turn))
        card=p["table"][v.J]
        state,_=purchase_state(a,p,card,dict(coins=a["coins"]-card["cost"],store=[]),slot=1)
        self.assertEqual((state["victoriaPurchases"],state["victoriaPending"]),(3,1))
        self.assertFalse(state["inventory"])
        self.assertNotIn("victoriaPending",a)
        self.assertFalse(can_track_gear(state,p,p["table"][v.KNIFE]))
        v.purchase(state,"陨星")
        self.assertEqual(state["victoriaPurchases"],3)
        after=new_round(state,dict(round=9,level=4,actualDifficulty=20,life=20,coins=12))
        self.assertEqual(after["victoriaPurchases"],3)
        self.assertEqual(after["victoriaPending"],1)

    def test_purchase_gear_and_lock(self):
        a=scene(coins=2)
        d=decide(a,v.KNIFE)
        self.assertEqual(d.action["op"],"buy")
        card=d.payload["card"]
        p=prepare(a,local_order(a,GameState.start(a).turn))
        b,_=rebuild_state(a,p,card,dict(coins=0,store=[]))
        self.assertEqual(b["inventory"],[v.KNIFE])
        self.assertEqual(b["gearHeld"][v.KNIFE],1)
        self.assertFalse(can_track_gear(b,p,card))
        a.update(coins=1)
        lock=decide(a,v.KNIFE).action
        self.assertEqual(lock["op"],"freeze")
        target=dict(name=lock["name"],round=8,slot=1,store=[v.KNIFE,"-"])
        self.assertTrue(lock_matches(target,9,[v.KNIFE,"慕斯"]))
        self.assertFalse(lock_matches(target,9,[v.TONIC,"慕斯"]))
        self.assertNotEqual(decide(scene(round=15,coins=1),v.KNIFE).action["op"],"freeze")

    def test_economy_live(self):
        self.assertEqual(decide(scene(level=3,round=6)).action["op"],"upgrade")
        self.assertEqual(decide(scene(round=9,coins=15)).action["op"],"roll")
        self.assertEqual(decide(scene(round=12,coins=15)).action["op"],"upgrade")
        self.assertNotEqual(decide(scene(round=12,coins=8)).action["op"],"upgrade")
        self.assertNotEqual(decide(scene(round=12,level=5,coins=20)).action["op"],"upgrade")
        self.assertEqual(decide(scene(round=9),"- 涤火杰西卡").action.get("name"),v.J)
        self.assertEqual(decide(scene(round=10,level=5),"多功能补剂 莫菲丝").action.get("name"),v.M)
        self.assertNotEqual(decide(scene(FINAL,7,round=13,coins=20)).action["op"],"upgrade")

    def test_bonus_only_when_worn_and_no_chained_proc(self):
        s=scene(FINAL,layers={v.VI:200},inventory=[v.KNIFE])
        u=s["roster"][0]
        self.assertEqual(v.attack_effects(u,s["active"],s["layers"]),(1.,0.))
        u["equipment"]=[v.KNIFE+"★",dict(name=v.KNIFE,elite=True)]
        self.assertEqual(v.attack_effects(u,s["active"],s["layers"]),(2.85,1.))
        self.assertEqual(v.attack_effects(u,{},s["layers"]),(1.,1.))
        from stronghold.combat.estimate import fighter
        a=fighter(u,s,Board(s["map"]),s["roster"])
        self.assertEqual(a["victoriaDamage"],2.85)
        self.assertEqual(a["extra_arts"],1.)

    def test_fixed_wrong_way_and_missing_equipment(self):
        s=scene(FINAL,7,round=10)
        for u in s["roster"]:
            u["fixed"]=True
        j,p=s["roster"][1:3]
        p["facing"]="左" if p["pos"][0]<=j["pos"][0] else "右"
        a=formation_plan(s)["after"]
        self.assertFalse(a["copyLayers"])
        self.assertEqual(a["victoria"]["jessica"][0]["gain"][v.VI],28)

    def test_no_six_from_duplicate(self):
        s=scene(FINAL.replace("凯瑟琳","慕斯"),8)
        self.assertEqual(s["active"][v.VI],5)
        audit=formation_plan(s)["after"]["victoria"]
        self.assertFalse(audit["sharing"])
        self.assertFalse(audit["neighbors"])
        self.assertFalse(audit["duration"])

    def test_midgame_and_boss(self):
        a=scene(FINAL,8,map="m04",round=10,layers={v.VI:230,v.AG:100},laneLoads={"上":.5,"下":.5})
        y=formation_plan(a)
        z=y["after"]
        self.assertFalse(z["unblocked"])
        self.assertEqual(z["victoria"]["jessica"][0]["gain"],{v.VI:32,v.GUARD:32})
        self.assertIn(dict(uid=3,target=2,gain={v.VI:32,v.GUARD:32}),z["copyLayers"])
        a.update(round=15,laneLoads={},bossCenter=[8,3],bossSize=[3,5])
        y=formation_plan(a)
        z=y["after"]["victoria"]
        self.assertTrue(z["hit"] and z["agile"] and z["sharing"])
        self.assertEqual(z["duration"],53)
        x,y0,d=next(row[2:] for row in y["units"] if row[0]==z["main"])
        self.assertTrue(reach(dict(a["roster"][0],facing=d),(x,y0)) & hitbox(a["bossCenter"],a["bossSize"]))
        for i,_,xx,yy,_ in y["units"]:
            if i in z["neighbors"]:
                self.assertEqual(max(abs(xx-x),abs(yy-y0)),1)
