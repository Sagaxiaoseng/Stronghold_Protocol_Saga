"""只读统计，不依赖实机截图、Maa 或特定对局目录。"""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from stronghold.live.action_audit import _split, audit, markdown


class ActionAuditTest(unittest.TestCase):
    def test_stopped_coordinate_prefix_is_not_the_entire_order(self):
        self.assertEqual(_split("541 610;541 675;w.62;935 610;935 675;1094 505", 3, 15), {"card": 3})
        self.assertEqual(_split("541 610;541 675", 0, 10), {"blocked": 0})
        self.assertEqual(_split("391 573;575 286;1043 692", 1, 10), {"inspect": 1})

    def test_sale_only_after_selection_and_multiple_input_ambiguity(self):
        self.assertEqual(_split("391 573;w.49;575 286;1043 692", 3, 10), {"sale": 2, "tab": 1})
        self.assertEqual(_split("equip m04 1 52 a b;1043 692", 4, 10), {"other": 4})
        self.assertEqual(_split("place m04 b1 52 右 余", 4, 10), {"position": 4})
        self.assertEqual(_split("skill 7;300 669;300 669;scan", 3, 7), {"skill": 1, "upgrade": 2})

    def test_real_deltas_and_elapsed_allocation(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            records = root/"记录"
            records.mkdir()
            starts = [[10, "1011 661"], [13, "auto"], [18, "1043 692;484 573;575 286"],
                      [22, "ready-reviewed 11"], [23, "watch 11 90"]]
            ends = [[9,"0","open","ready",25,True]]
            for i, (stop, count) in enumerate([(12,26),(16,29),(21,32),(22.5,33),(113,33)]):
                ends.append([stop,str(i+1),starts[i][1],"ready",count,True])
            for key, rows in [("start", starts), ("end", ends)]:
                (records/f"{key}.jsonl").write_text("".join(json.dumps(r)+"\n" for r in rows),encoding="utf8")
            (root/"round_markers.json").write_text("[[11,12]]",encoding="utf-8-sig")
            data = audit(records)
            self.assertEqual(data["totals"]["inputs"],8)
            self.assertEqual(data["rounds"][0]["directed"],1)
            self.assertEqual(data["rounds"][11]["directed"],4)
            self.assertEqual(data["categories"]["sale"]["seconds"],2)
            self.assertEqual(data["categories"]["tab"]["seconds"],1)
            self.assertEqual(data["categories"]["sale"]["exactSeconds"],0)
            self.assertEqual(data["watch"][0]["seconds"],90)
            self.assertIn("R11",markdown(data))
            (root/"round_markers.json").unlink()
            self.assertNotIn("按回合归因",markdown(audit(root)))
