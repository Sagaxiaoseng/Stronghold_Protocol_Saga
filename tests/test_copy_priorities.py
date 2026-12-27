"""同一局面的第 4、5、6 张在实际分档入口重算。"""
import unittest

from stronghold.market.roll_policy import prepare, confirmed, replan_purchase
from stronghold.strategy.ratings import counts
from tests.test_stack_lineups import setup


CASES = (
    ("空弦* 寒檀 灰喉 角峰 拉普兰德", "远见", 24),
    ("霍尔海雅* 空弦* 艾雅法拉 角峰 镜匠", "奥术", 16),
    ("旅骨* 海沫* 温蒂 流明 角峰", "伊比利亚", 18),
    ("砾* 野鬃 远牙 角峰 镜匠", "卡西米尔", 12),
)


def scene(index, extra=0):
    names,bond,_=CASES[index]
    n=names.split()[0].rstrip("*")
    s=setup(names+(" "+n)*extra,route="关闭",bondGoals={bond:None},level=5,
            events={"deploys":3},store=["-",n,"-","-","-","-"])
    for u,p in zip(s["roster"],([3,3],[3,2],[2,1],[4,3],[3,4])):
        u["pos"]=p
        if u["name"]=="海沫":
            u["sellPrice"]=8
    return s


def run(s,weight=88):
    n=s["store"][1]
    plan=prepare(s,dict(round=8,weights={n:weight},risk="宽裕",rolls=2,maxBuys=3))
    obs=dict(s,screen="shop",remaining=plan["maxBoard"]-plan["occupied"])
    return plan,confirmed(plan,obs,dict(obs),0)


class CopyPriorities(unittest.TestCase):
    def test_fourth_has_a_real_square_sixth_can_merge(self):
        for i,(_,bond,expected) in enumerate(CASES):
            for extra in (0,2):
                with self.subTest(bond=bond,copy=4+extra):
                    s=scene(i,extra)
                    p,d=run(s)
                    row=p["table"][s["store"][1]]
                    self.assertEqual(d["op"],"buy")
                    self.assertEqual(row["lineup"]["ownedCopies"],3+extra)
                    self.assertEqual(row["merge"],extra==2)
                    fit=row["stackFit"]
                    self.assertEqual(fit["bodies"],2)
                    self.assertNotIn(fit["pos"],[u.get("pos") for u in s["roster"]])
                    if extra:
                        self.assertEqual(fit["gain"][bond],expected)

    def test_fifth_does_not_occupy_fourths_square(self):
        for i in range(len(CASES)):
            s=scene(i)
            n=s["store"][1]
            s["store"][2]=n
            p,d=run(s)
            self.assertEqual(d["op"],"buy")
            post=dict(s,screen="shop",store=s["store"].copy(),coins=s["coins"]-d["cost"])
            post["store"][d["slot"]-1]="-"
            _,new=replan_purchase(s,p,d,post)
            row=new["table"][n]
            self.assertEqual(row["lineup"]["ownedCopies"],4)
            self.assertTrue(row["stackFit"]["waiting"])
            self.assertFalse(row["stackFit"]["gain"])
            self.assertLess(row["score"],80)
            self.assertIn("reviewOnly",row)

    def test_no_room_no_upgrade_of_priority(self):
        for i in range(len(CASES)):
            for full in (True,False):
                s=scene(i)
                for u in s["roster"]:
                    u["fixed"]=True
                if full:
                    s["maxBoard"]=5
                else:
                    s["avoidTiles"]=[[x,y] for x in range(1,8) for y in range(1,5)]
                p,d=run(s,100)
                row=p["table"][s["store"][1]]
                self.assertNotIn("stackFit",row)
                self.assertLess(row["score"],60)
                self.assertNotEqual(d["op"],"buy")

    def test_live_price_reach_redeploy_and_veto(self):
        s=scene(2)
        del s["roster"][1]["sellPrice"]
        self.assertNotIn("stackFit",run(s)[0]["table"]["旅骨"])
        s=scene(1)
        s["laneLoads"]={"上":0,"下":0}
        self.assertLess(run(s)[0]["table"]["霍尔海雅"]["score"],60)
        s=scene(3)
        s["events"]={"deploysByUid":{"1":6}}
        p,d=run(s)
        self.assertEqual(p["table"]["砾"]["stackFit"]["gain"],{"卡西米尔":2})
        self.assertNotEqual(d["op"],"buy")
        for i in range(len(CASES)):
            s=scene(i)
            p,d=run(s,0)
            self.assertEqual(p["table"][s["store"][1]]["score"],0)
            self.assertNotEqual(d["op"],"buy")

    def test_bench_transfer_does_not_transfer_to_its_field_copy(self):
        s=scene(0,1)
        u=s["roster"][-1]
        u["extraBond"]="伊比利亚"
        self.assertEqual(counts(s["roster"])["伊比利亚"],0)
        u["pos"]=[1,1]
        self.assertEqual(counts(s["roster"])["伊比利亚"],1)

    def test_midgame_same_store_different_main(self):
        from tests.test_route_thresholds import scene as threshold_scene, TWO
        s=threshold_scene(TWO,focus=False)
        order=dict(round=8,weights={"旅骨":95,"伺夜":95,"砾":95,"折光":95},risk="宽裕",rolls=1)
        def cards(bond):
            return prepare(dict(s,bondGoals={bond:None}),order)["table"]
        yan=cards("炎")
        for n,b in (("旅骨","伊比利亚"),("伺夜","叙拉古"),("砾","卡西米尔")):
            self.assertLess(yan[n]["score"],60)
            self.assertGreater(cards(b)[n]["model"],yan[n]["model"])
        self.assertTrue(yan["折光"]["lineup"]["filler"])
        self.assertLess(yan["折光"]["score"],60)

    def test_main_engine_still_reviewed_between_three_and_six(self):
        from tests.test_iberia_routes import state
        s=state("海沫* 温蒂 流明",route="伊比利亚",level=5,actualDifficulty=19,
                store=["-","旅骨","-","-","-","-"])
        p,d=run(s)
        self.assertEqual((d["op"],d.get("name")),("review","旅骨"))
        self.assertTrue(p["table"]["旅骨"]["lineup"]["seek"])
        s["roster"][0]["sellPrice"]=8
        p,d=run(s)
        self.assertEqual(d["op"],"buy")
        self.assertEqual(p["table"]["旅骨"]["stackFit"]["gain"]["伊比利亚"],9)
