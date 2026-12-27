"""无客户端即可测试数据衔接。本局截图存在时还可回放核对。"""
from stronghold.paths import PROFILES, LOCAL, LOCAL_HISTORY
import json
import unittest

from stronghold.live.live_plan import integrate

RUN = LOCAL_HISTORY/"个人15_第2轮_五次刷新"
PROFILE = json.loads((PROFILES/"个人15示例.json").read_text(encoding="utf8"))


def sample():
    return dict(actualDifficulty=15, round=1, life=25, level=1, coins=0,
                board=[dict(name="卡达",pos=[3,3])], bench=[dict(name="褐果",slot=9)],
                store=[dict(slot=1,kind="equipment",name="雪祀之衣"),
                       dict(slot=2,kind="operator",name="地灵")],
                previews=[dict(round=1,seen=["源石虫","猎狗pro"])])


class Transfer(unittest.TestCase):
    def test_held_vs_offered(self):
        report = integrate(sample(),PROFILE)
        self.assertEqual(report["state"]["mode"],"个人20")
        self.assertEqual(len(report["state"]["roster"]),2)
        self.assertEqual(list(report["decision"]["positions"].values()),[[3,3]])
        self.assertIsNone(report["state"]["roster"][1]["pos"])
        self.assertEqual(report["offers"][0]["name"],"地灵")
        self.assertFalse(report["offers"][0]["affordable"])

    def test_preview_round(self):
        report = integrate(sample(),PROFILE)
        self.assertEqual(report["current"]["cases"],1)
        self.assertEqual(report["next"]["round"],2)
        self.assertIsNone(report["next"]["observation"])
        self.assertGreater(report["next"]["cases"],1)

    def test_incomplete_observation(self):
        for patch in (dict(bench=[dict(name=None)]),dict(board=None),dict(level=None),dict(coins=None)):
            report = integrate(dict(sample(),**patch),PROFILE)
            self.assertNotIn("decision",report)
            self.assertIn("current",report)

    def test_incorrect_positions(self):
        board = [dict(name=n,pos=[3,3]) for n in ["卡达","褐果"]]
        report = integrate(dict(sample(),board=board,bench=[]),PROFILE)
        self.assertNotIn("decision",report)
        self.assertTrue(report["issues"])


@unittest.skipUnless((RUN/"第5刷.png").is_file() and (LOCAL/"外观.npz").is_file(),"本机私有截图未安装")
class Replay(unittest.TestCase):
    def test_frames(self):
        from stronghold.live.live import load_image
        from stronghold.live.maa_reader import MaaReader
        from stronghold.live.live_vision import Gallery, Vision
        from stronghold.live.live_vision import normalized
        def read(name): return load_image(LOCAL_HISTORY/"早期识别测试"/(name+".png"))
        with MaaReader(False) as reader:
            vis=Vision(reader,PROFILE,Gallery(LOCAL/"外观.npz"))
            self.assertEqual(vis.detail_name(read("场上详情")),"卡达")
            self.assertEqual(vis.detail_name(read("整备区详情")),"褐果")
            preview=vis.scan(read("第1轮预览"))
            self.assertEqual(preview["screen"],"preview")
            hint=preview["previews"][0]
            self.assertEqual(hint["seen"],["源石虫","猎狗pro"])
            old=vis.scan(read("第1轮备战"),hint)
            self.assertEqual(old["board"][0]["pos"],[3,3])
            self.assertEqual(old["bench"][0]["name"],"褐果")
            self.assertEqual(old["bench"][0]["slot"],9)
            self.assertEqual(vis.scan(read("第1轮战中"))["deploymentPoints"],15)
            self.assertEqual(vis.scan(read("第1轮初始"))["coins"],4)
            self.assertEqual(vis.scan(read("第1轮买入卡达"))["coins"],2)
            expected = ["源石溶剂 慕斯 地灵 镜匠","雪祀之衣 陨星 镜匠 镜匠","虹彩活血饮料 地灵 野鬃 镜匠",
                        "虹彩活血饮料 拉普兰德 镜匠 陨星","随身身份牌 褐果 镜匠 野鬃"]
            for i,names in enumerate(expected,1):
                im=load_image(RUN/f"第{i}刷.png")
                obs=vis.scan(im,hint)
                self.assertEqual(obs["previews"],[])
                self.assertEqual([c["name"] for c in obs["store"]],names.split())
                self.assertEqual((obs["actualDifficulty"],obs["round"],obs["level"],obs["coins"]),(15,2,1,5-i))
                self.assertEqual({u["name"]:u["pos"] for u in obs["board"]},{"卡达":[2,2],"褐果":[2,1]})
                self.assertEqual(obs["bench"],[])
                self.assertIn("decision",integrate(obs,PROFILE))
            with self.assertRaises(ValueError):
                normalized(im[:,:1400])


if __name__=="__main__":
    unittest.main()
