"""本地短输出、重启续接和旧帧保护。所有测试都无需游戏窗口。"""
from stronghold.paths import PROFILES
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from stronghold.live.local_turn import Session, read, pack, session_path, after_roll, score
from stronghold.live.live_plan import integrate
from tests.test_live_plan import sample,PROFILE
from tests.test_economy import SAFE


def example():
    s=read(PROFILES/"单人16_第8回合.json")
    return dict(s,actualDifficulty=16)

class LocalTurn(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.a=Session(self.root)

    def test_recovery(self):
        state=example()
        state["mode"]="联机终极"
        self.assertEqual(self.a.accept(state)["op"],"roll")
        b=Session(self.root)
        self.assertEqual(b.resume()["stateRound"],8)
        self.assertEqual(b.resume()["model"],"个人20")
        self.assertIsNone(b.accept(state))
        self.assertEqual(b.resume()["step"],1)
        self.assertIn("roster",b.resume())
        self.assertLess(len(pack(b.last["reply"])),len(pack(read(self.root/"steps"/"00001.json")["brief"])))
        with self.assertRaises(ValueError):
            b.accept(dict(state,round=7))
        self.assertEqual(read(b.pointer)["step"],1)

    def test_unknown(self):
        self.a.accept(example())
        v=self.a.accept(dict(observation=dict(actualDifficulty=16,round=9),analysis=dict(issues=["未知干员"])))
        self.assertEqual(v["op"],"check")
        x=Session(self.root).resume()
        self.assertEqual(x["stateRound"],8)
        self.assertEqual(x["lastGood"],1)
        self.assertEqual(x["last"]["r"],9)
        self.assertNotIn("name",x["last"])
        with self.assertRaises(ValueError):
            self.a.accept(dict(onlyRoll=True,observation={}))

    def test_partial_shop(self):
        obs=dict(screen="shop",level=4,coins=10,round=6,board=[dict(pos=[3,2])],bench=[dict(slot=2)],
                 store=[dict(name="灰喉"),dict(kind="empty"),dict(name=None)],issues=["未知干员"])
        item=self.a.accept(dict(observation=obs,analysis={}))
        self.assertEqual(item["shop"],["灰喉","-","?"])
        self.assertEqual(item["op"],"check")
        self.assertEqual(item["unknownBoard"],[[3,2]])
        self.assertEqual(item["unknownBench"],[2])
        self.assertEqual(item["gold"],10)

    def test_strict_roll(self):
        s=example()
        self.a.accept(dict(state=s,combat=SAFE))
        before=self.a.last
        obs=dict(round=8,life=23,level=4,coins=16,screen="shop",remaining=0,actualDifficulty=16,free=0,
                 store=["蜂鸣器","空弦","蛇屠箱","瑕光","伊桑","耶拉"])
        failures=[dict(round=9),dict(life=20),dict(level=5),dict(coins=17),
                  dict(remaining=1),dict(actualDifficulty=15),dict(store=s["store"]),
                  dict(store=[]),dict(screen="battle"),dict(bench=[dict(name="空弦")]),
                  dict(board=[dict(name="锏",pos=[3,2])]),dict(issues=["商店未核实"])]
        for bad in failures:
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                after_roll(before,dict(obs,**bad))
        with self.assertRaises(ValueError):
            after_roll(before,{k:v for k,v in obs.items() if k!="free"})
        v=self.a.accept(dict(onlyRoll=True,observation=obs))
        self.assertEqual(v["name"],"空弦")
        self.assertEqual(v["gold"],16)
        self.assertEqual(self.a.last["state"]["events"]["rolls"],1)
        self.assertEqual(s["coins"],17)

    def test_boss(self):
        state=read(PROFILES/"单人16_胄_原站位.json")
        v=self.a.accept(state)
        self.assertIn("首领站位",v["review"])
        self.assertEqual(v["unhealed"],["迷迭香"])
        self.assertIn("圣聆初雪",v["stun"])

    def test_16_as_20(self):
        obs=dict(sample(),actualDifficulty=16,mode="联机终极")
        x=integrate(obs,PROFILE)
        self.assertEqual(x["model"],"个人20")
        self.assertEqual(x["state"]["actualDifficulty"],16)
        for k in ["life","round","coins","level"]:
            self.assertEqual(x["state"][k],obs[k])

    def test_directory(self):
        with self.assertRaises(ValueError):
            session_path("../new")
        with self.assertRaises(ValueError):
            self.a.resume()

    def test_roman_levels(self):
        try:
            import numpy as np
            from stronghold.live.live_vision import Vision
        except ModuleNotFoundError as exc:
            if exc.name not in ("numpy", "cv2"):
                raise
            self.skipTest("没有实机识别依赖")
        class Fake:
            def __init__(self,level):
                self.level=level
            def line(self,im):
                return (self.level,.96)
        for lv,text in enumerate(("I","II","Ⅲ","iV","V","VI"),1):
            im=np.zeros((720,1152,3),np.uint8)
            x=430 if lv==1 else 299 if lv<=3 else 168
            im[603:629,x-15:x+15]=220
            if x<430: im[603:629,415:445]=250
            im[603:629,x-10:x-7]=10
            o=dict(issues=[])
            Vision(Fake(text)).level_shop(im,im,o)
            self.assertEqual(o.get("level"),lv)

    def test_first_upgrade_preview_roman_two_with_unreadable_numeral(self):
        try:
            from stronghold.live.live_vision import Vision
            import numpy as np
        except ModuleNotFoundError as exc:
            if exc.name not in ("numpy", "cv2"):
                raise
            self.skipTest("没有实机识别依赖")
        class Reader:
            def line(self,image):
                return "确认升级",.98
        image=np.zeros((720,1152,3),np.uint8)
        image[600:632,410:450]=235
        image[605:620,422:429]=10
        image[605:620,430:436]=10
        image[659:678,396:464]=[240,90,80]
        obs={"issues":[]}
        Vision(Reader()).level_shop(image,image,obs)
        self.assertEqual((obs["screen"],obs["upgradeTo"],obs["level"],len(obs["store"])),
                         ("upgradePending",2,1,4))
        self.assertEqual(len(obs["issues"]),1)

if __name__=="__main__":
    unittest.main()
