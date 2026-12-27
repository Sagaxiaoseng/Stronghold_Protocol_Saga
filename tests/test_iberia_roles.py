"""N19 泥沼。用原局面的持牌、朝向、等级和部分原始权重离线重算。"""
import unittest

from stronghold.combat.estimate import fighter
from stronghold.core.board import Board
from stronghold.market.roll_policy import prepare, decide
from stronghold.market.sale_value import sale_warning
from stronghold.strategy.bond_goals import tier_weight
from stronghold.strategy.lineup_value import blue_poison_bonus, iberia_dot, output_factor
from stronghold.strategy.operator_traits import amiya_extra, estimate, REFERENCE
from stronghold.strategy.ratings import Ratings, activated, counts


def mud(round_):
    if round_==8:
        team="镜匠51 卡达22 云迹 蓝毒32 空弦*33 深靛 旅骨43左 褐果21 罗比菈塔 海沫41 铃兰42下"
        layers={"精准":24,"灵巧":22,"伊比利亚":14,"聚合":4}
    elif round_==9:
        team="镜匠51 卡达 云迹 蓝毒 空弦*32 深靛 旅骨42下 夜莺 海沫41 铃兰 华法琳22 夜莺43下 流明33 远牙31 华法琳 海沫"
        layers={"精准":45,"伊比利亚":24,"灵巧":26,"聚合":10}
    else:
        team="镜匠51 云迹 空弦*32 旅骨42下 海沫41 铃兰 华法琳22 夜莺*43下 流明33 远牙31 华法琳 海沫 塞雷娅 历阵锐枪芬"
        layers={"精准":68,"灵巧":31,"伊比利亚":43,"聚合":35,"远见":14}
    roster=[]
    for uid,item in enumerate(team.split(),1):
        facing=item[-1] if item[-1] in ("下","左") else "右"
        item=item.rstrip("下左")
        pos=list(map(int,item[-2:])) if item[-2:].isdigit() else None
        label=item[:-2] if pos else item
        roster.append(dict(uid=uid,name=label.rstrip("*"),elite=label.endswith("*"),pos=pos,
                           facing=facing,equipment=[]))
    return dict(mode="个人20",actualDifficulty=19,map="m06",protocol="小贾斯汀",custom={},
                types=["频次","元素"],bans="炎 维多利亚 谢拉格 萨尔贡 乌萨斯 迅捷 灵巧 远见 突袭 不屈".split(),
                route="自动" if round_==9 else "伊比利亚",round=round_,level=4 if round_<10 else 5,
                life=6,coins={8:11,9:5,10:7}[round_],upgradeCost={8:11,9:10,10:13}[round_],
                active=activated(counts(roster)),layers=layers,roster=roster,store=[])


class IberiaRoles(unittest.TestCase):
    def test_keep_pairs_and_carry_without_double_counting_the_bench(self):
        s=mud(8)
        plan=prepare(s,dict(round=8,rolls=2,weights={"蓝毒":78,"旅骨":85,"海沫":78,"夜莺":75,
                            "远牙":65,"霍尔海雅":100,"华法琳":96}))
        cards=plan["table"]
        for n in ("旅骨","海沫","霍尔海雅"):
            self.assertGreaterEqual(cards[n]["score"],80)
        for n in ("远牙","夜莺"):
            self.assertLess(cards[n]["score"],60)
        self.assertEqual(cards["蓝毒"]["lineup"]["role"],"输出核心")
        self.assertTrue(sale_warning(plan["saleBook"],{3}))
        self.assertEqual(cards["旅骨"]["lineup"]["ownedCopies"],1)
        self.assertEqual(s["active"]["精准"],2)
        obs=dict(s,screen="shop",remaining=0,store=["-","远牙","旅骨","夜莺","-","-"])
        a=decide(plan,obs)
        self.assertEqual((a["op"],a.get("name")),("buy","旅骨"))

    def test_filler_merge_is_not_a_core_merge(self):
        s=mud(9)
        orders=dict(round=9,weights={"旅骨":65,"海沫":100,"夜莺":100,"蓝毒":0})
        cards=prepare(s,orders)["table"]
        self.assertTrue(cards["夜莺"]["merge"])
        self.assertTrue(cards["夜莺"]["lineup"]["rewardOnly"])
        self.assertLess(cards["夜莺"]["score"],60)
        self.assertGreaterEqual(cards["海沫"]["score"],80)
        self.assertEqual(cards["蓝毒"]["score"],0)
        for changes in (dict(round=14),dict(life=2)):
            q=Ratings(dict(s,**changes),dict(verdict="临界"))
            self.assertFalse(q.next_copy("夜莺")["lineup"]["rewardOnly"])

    def test_unlisted_engine_stops_for_review_and_zeros_are_not_overridden(self):
        s=mud(8)
        obs=dict(s,screen="shop",remaining=0,store=["-","旅骨","-","-","-","-"])
        def action(**kw):
            p=prepare(s,dict(round=8,weights={"华法琳":98,**kw},rolls=2))
            return decide(p,obs)["op"]
        self.assertEqual(action(),"review")
        self.assertEqual(action(旅骨=0),"roll")

    def test_shared_target_and_real_trigger_count(self):
        s=mud(10)
        p=prepare(s,dict(round=10,weights={"蓝毒":0,"阿米娅（医疗）":78}))
        self.assertIn("蓝毒",p["disabledTargets"])
        self.assertEqual(p["table"]["蓝毒"]["score"],0)
        self.assertGreaterEqual(p["table"]["阿米娅（医疗）"]["score"],80)
        q=Ratings(s,dict(verdict="临界"))
        a=q.next_copy("阿米娅（医疗）")
        self.assertTrue(a["lineup"]["jointSupport"])
        self.assertEqual(a["layers"]["link"],"空弦")
        self.assertEqual(a["layers"]["gain"],{"精准":7,"远见":7})
        u=dict(name="空弦",pos=[3,2])
        self.assertEqual(amiya_extra(u,1,10,[1,1]),7)
        self.assertEqual(amiya_extra(u,2,10,[1,2]),28)
        for direction,expected in [("右",7),("左",0)]:
            ctx=dict(REFERENCE,warfarins=[dict(name="华法琳",pos=[2,2],facing=direction)])
            got=estimate("阿米娅（医疗）",False,{"精准":2},ctx,[u])
            self.assertEqual(got["gain"].get("精准",0),expected)

    def test_iberia_poison_and_personal_attack_are_separate(self):
        ls={"伊比利亚":201}
        three,six={"伊比利亚":3},{"伊比利亚":6}
        self.assertEqual(blue_poison_bonus(False,three,ls),1.)
        self.assertAlmostEqual(blue_poison_bonus(True,three,ls),2.01)
        self.assertEqual(iberia_dot(["伊比利亚"],six,ls),2*iberia_dot(["伊比利亚"],three,ls))
        self.assertEqual(iberia_dot(["精准"],six,ls),0)
        s=mud(8)
        u=s["roster"][3]
        def actual(active):
            return fighter(u,dict(s,active=active,layers=ls),Board("m06"),s["roster"])
        self.assertAlmostEqual(actual(three)["atk"],2*actual({})["atk"])
        self.assertAlmostEqual(actual(six)["atk"],actual(three)["atk"])
        self.assertGreater(output_factor("蓝毒",True,six,ls,100,["伊比利亚"]),
                           output_factor("蓝毒",False,three,ls,100,["伊比利亚"]))

    def test_precision_tiers_depend_on_recipient_and_round(self):
        s=mud(8)
        # 留一个空位。若必须拆聚合或撤掉蓝毒才凑满三人，不能按无代价补位处理。
        s["roster"][-1]["pos"]=None
        s["active"]=activated(counts(s["roster"]))
        for r in (8,15):
            q=Ratings(dict(s,round=r,layers=dict(s["layers"],精准=150)),dict(verdict="宽裕"))
            p=q.next_copy("霍尔海雅")
            self.assertEqual(p["lineup"]["routePriority"],r==15)
            if r==15:
                self.assertIn("蓝毒",p["lineup"]["why"])
        self.assertLess(tier_weight("精准",2,8,False),tier_weight("精准",2,15,False))
        for n in ("炎","谢拉格"):
            self.assertLess(tier_weight(n,5,8,False),tier_weight("伊比利亚",5,8,False))
