import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch

from stronghold.live.bench_sale import sell_plan
from tests.test_auto_batch import unit,yan


class BenchSale(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.pilot=SimpleNamespace(reader=Mock(),work=Path(temp.name),map_profile={})
        self.s=dict(yan(),bans=[])
        self.s["roster"]+=[unit(20,"至简",slot=1),unit(21,"温蒂",slot=2)]
        self.m=Mock()
        def replace(name,**kwargs):
            ctx=patch("stronghold.live.bench_sale."+name,**kwargs)
            self.addCleanup(ctx.stop)
            return ctx.start()
        replace("Verified",return_value=self.m)
        self.m.frame.return_value=("frame","img")
        self.m.stable.side_effect=[(n,n) for n in [6,6,7,7,7,7,10,10]]
        replace("Vision").return_value.coins.side_effect=lambda f,i:f
        loc={tuple(u["pos"]) if u.get("pos") else u["slot"] for u in self.s["roster"]}
        replace("marker",side_effect=lambda img,board,p:
                (p,0) if p in loc and not (img>6 and p==1 or img>7 and p==2) else None)
        self.check=replace("check_detail")
        self.gear=replace("detail",side_effect=[("至简",(None,None))]*2+[("温蒂",(None,None))]*2)

    def test_verified_ledger_and_balance(self):
        result=sell_plan(self.pilot,self.s,[20,21])
        self.assertEqual((result["op"],result["coins"]),("sold",10))
        self.assertEqual(self.m.click.call_count,4)
        self.assertEqual(self.check.call_count,4)
        state=json.loads((self.pilot.work/"sell_state.json").read_text(encoding="utf8"))
        self.assertEqual(state["roster"],self.s["roster"][:-2])
        self.assertEqual(self.s["coins"],6)

    def test_validate_entire_list_before_selection(self):
        for ids in ([20,20],[20,1],[20,9],[20,99],[],[True]):
            self.assertEqual(sell_plan(self.pilot,self.s,ids)["op"],"review")
        self.s["roster"][-1]["equipment"]=["精准狙击镜"]
        self.assertEqual(sell_plan(self.pilot,self.s,[20,21])["op"],"review")
        self.s["roster"].append(unit(22,"至简",slot=4))
        self.assertEqual(sell_plan(self.pilot,self.s,[20])["op"],"review")
        self.m.click.assert_not_called()

    def test_wrong_gear_in_second_read(self):
        self.gear.side_effect=[("至简",(None,None)),("至简",("精准狙击镜",None))]
        r=sell_plan(self.pilot,self.s,[20])
        self.assertEqual((r["op"],self.m.click.call_count),("review",1))
        self.assertEqual(r["completed"],[])

    def test_uncertain_second_sale_never_repeated(self):
        self.m.stable.side_effect=[(n,n) for n in [6,6,7,7,7,7,7]]
        result=sell_plan(self.pilot,self.s,[20,21])
        self.assertEqual((result["op"],result["pending"],result["coins"]),("review",21,7))
        self.assertEqual(self.m.click.call_count,4)
        self.assertEqual(len(result["completed"]),1)
        saved=json.loads((self.pilot.work/result["checkpoint"]).read_text(encoding="utf8"))
        self.assertEqual(saved["coins"],7)
        self.assertEqual(saved["roster"][-1]["uid"],21)
