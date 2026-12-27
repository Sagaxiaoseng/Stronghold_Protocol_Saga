"""用同一张地图验证终端能上场、能命中，并能获得声称的增益。"""
import unittest

from stronghold.combat.boss_position import agility, hitbox
from stronghold.core.board import reach
from stronghold.strategy.end_turn import finisher_value, formation_plan
from tests.test_market_guards import state


def scene(roster,route,limit):
    return state(roster,round=15,map="m06",level=5,maxBoard=limit,actualDifficulty=20,route=route,
                 bossCenter=[8,3],bossSize=[3,5],laneLoads={},custom={"赤刃明霄陈":5},
                 layers={"精准":135,"灵巧":80,"奥术":120,"谢拉格":100,"莱塔尼亚":120,"炎":150})


class FinisherFormation(unittest.TestCase):
    def check_output(self,s):
        result=formation_plan(s)
        audit=result["after"]
        field=[dict(s["roster"][uid-1],pos=[x,y],facing=d) for uid,_,x,y,d in result["units"]]
        main=next(u for u in field if u["uid"]==1)
        self.assertTrue(reach(main,tuple(main["pos"])) & hitbox(s["bossCenter"],s["bossSize"]))
        coverage=agility(dict(s,active=audit["active"]),field,None)
        self.assertTrue(coverage["coveredBy"][main["name"]])
        row=audit["finishers"][0]
        self.assertTrue(row["hit"] and row["agile"])
        self.assertGreater(row["score"],0)
        return audit

    def test_elf_mages_get_precision_agility_arcane_and_home(self):
        for home,roster in (
                ("莱塔尼亚","艾雅法拉 霍尔海雅 空弦 承曦格雷伊 华法琳 薇薇安娜 车尔尼 地灵"),
                ("谢拉格","圣聆初雪 霍尔海雅 空弦 雪猎 华法琳 卡达 凛御银灰 地灵")):
            with self.subTest(home=home):
                audit=self.check_output(scene(roster,"精灵奥"+home,7))
                self.assertIn(1,audit["precisionTargets"])
                for bond in ("精准","奥术",home):
                    self.assertGreaterEqual(audit["active"][bond],3)

    def test_chen_prefers_yan_and_agility(self):
        s=scene("赤刃明霄陈 风絮 仇白 华法琳 空弦 霍尔海雅 雪猎 卡达","炎灵巧",4)
        audit=self.check_output(s)
        self.assertGreaterEqual(audit["active"]["炎"],3)
        self.assertNotIn(1,audit["precisionTargets"])
        def value(extra):
            return sum(finisher_value("赤刃明霄陈",{"炎",extra},
                       {"炎":3,"灵巧":2,"精准":3,"奥术":3,"谢拉格":3},s["layers"],"炎灵巧",True))
        self.assertEqual(value("精准"),value(None))
        self.assertEqual(value("奥术"),value(None))
        self.assertGreater(value("谢拉格"),value(None))

    def test_missed_boss_cannot_earn_finisher_bonus(self):
        s=scene("赤刃明霄陈 风絮 仇白 华法琳","炎灵巧",4)
        s["roster"][0].update(pos=[1,1],facing="左",fixed=True)
        audit=formation_plan(s)["after"]
        self.assertIn(1,audit["miss"])
        self.assertFalse(audit["finishers"][0]["hit"])
        self.assertEqual(audit["finishers"][0]["score"],0)

    def test_swift_needs_two_members_and_200_layers(self):
        s=scene("烛煌 W 风絮 仇白 华法琳","炎迅捷",5)
        for layers,missing,ready in [(199,False,False),(200,False,True),(200,True,False)]:
            with self.subTest(layers=layers,missing=missing):
                s["layers"]["迅捷"]=layers
                s["roster"][1]["benchOnly"]=missing
                row=formation_plan(s)["after"]["finishers"][0]
                self.assertTrue(row["hit"])
                self.assertEqual(row["score"]>0,ready)
