import json
from pathlib import Path
import tempfile
import unittest

from stronghold.live.loop_report import report


class RoundClockTest(unittest.TestCase):
    def test_reused_counter_and_ready_retry(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            rec = root/"记录"
            rec.mkdir()
            def save(name, data):
                (rec/(name+".jsonl")).write_text(
                    "\n".join(json.dumps(x) for x in data), encoding="utf8")
            cmd = "ready-reviewed 1 watch"
            save("start", [[0,"new"],[2,"auto"],[6,cmd]])
            save("end", [[0,"a","new","paused",50,True],
                         [4,"b","auto","ready",53,True],
                         [41,"c",cmd,"ready",55,True]])
            save("ready", [dict(time=8,clicks=2,recovered=True)])
            save("watch", [[9,40,cmd,dict(watchedRound=1,screen="shop",life=23)]])
            data = report(root, 1)["total"]
            self.assertEqual((data["operation"],data["battle"]), (8,31))
            self.assertEqual((data["auto"],data["inputs"]), (4,5))
            self.assertEqual((data["autoPct"],data["scriptPct"]), (80,25))
