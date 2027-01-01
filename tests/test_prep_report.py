import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from stronghold.live.prep_report import compare,export,first_time


class PrepReport(unittest.TestCase):
    def test_each_round_uses_its_own_limit(self):
        rows=compare([dict(round=i,operation=65.001 if i==2 else 65,screen="shop")
                      for i in range(1,16)])
        self.assertEqual([r["round"] for r in rows if r["overtime"]],[2])
        self.assertEqual([rows[i]["limit"] for i in (0,3,5,6,8,12,13,14)],[65,95,100,105,125,150,195,215])
        self.assertEqual(rows[1]["delta"],.001)

    def test_missing_observation_does_not_mix_combat_and_preparation(self):
        for r,view in [(2,"shop"),(1,"review"),(1,"timeout")]:
            with self.assertRaises(ValueError):
                compare([dict(round=r,operation=10,screen=view)])

    def test_export_splits_at_watch_and_includes_ready_time_once(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            rec=root/"记录"
            rec.mkdir()
            def put(name,values):
                (rec/(name+".jsonl")).write_text("\n".join(json.dumps(v) for v in values),encoding="utf8")
            with self.assertRaises(ValueError):
                put("start",[])
                first_time(root)
            put("start",[[10,"skill 1"],[76,"fight 1"],[162,"fight 2"]])
            put("end",[[0,"0","open","ready",0,True],[12,"1","skill 1","ready",1,True],
                       [110,"2","fight 1","ready",3,True],[220,"3","fight 2","ready",4,True]])
            put("watch",[[80,110,"fight 1",dict(screen="bounty",watchedRound=1)],
                         [165,220,"fight 2",dict(screen="result",watchedRound=2)]])
            put("ready",[dict(round=1,time=80,screen="battle",seconds=4,clicks=2)])
            a,b=export(root)
            self.assertEqual((a["operation"],a["battle"],a["auto"],a["readySeconds"]),(70,30,1,4))
            self.assertEqual((b["operation"],b["battle"],b["delta"]),(55,55,-10))
            with (root/"逐回合准备时间.csv").open(encoding="utf-8-sig") as f:
                rows=list(csv.DictReader(f))
            self.assertEqual(len(rows),2)
            self.assertIn("估算",rows[0]["准备起点依据"])
            (rec/"first_shop.json").write_text(json.dumps(dict(time=9,source="scan")),encoding="utf8")
            self.assertEqual(export(root)[0]["operation"],71)
