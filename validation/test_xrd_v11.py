"""Checks shared by the project and the offline member distribution."""
import csv
import json
from pathlib import Path
from tempfile import mkdtemp
import sys
import unittest
import numpy as np
from scipy.sparse import csr_matrix

if (Path(__file__).resolve().parents[1]/"bin/start.py").is_file():
    source=Path(__file__).resolve().parents[1]/"bin"
else:
    source=Path(__file__).resolve().parents[1]/"scripts/xrd_practical"
sys.path.insert(0,str(source))
from start import environment
environment()
from dashboard import lights
from decisions import Decisions
from paired_lebail import extract,rwp,intensity_statistics
from spherical import should_try,continuous_min


class V11Tests(unittest.TestCase):
    def test_terminal_floor_overlapping_doublets(self):
        x=np.linspace(-3,3,180)
        a=np.exp(-x*x/.2)
        A=csr_matrix(np.column_stack([a,a,np.exp(-(x-.25)**2/.2)]))
        y=20+A@np.array([22.,12.,17.])+3*np.sin(4*x)-1
        w=1/y
        w[5:10]=0
        seed=np.array([7.,20.,9.])
        u,history=extract(A,seed,y,w,20.)
        self.assertGreaterEqual(len(history),4)
        self.assertTrue((u>=0).all())
        self.assertLess(max(abs(np.diff(history[-3:]))),.01)
        self.assertLess(rwp(y,20+A@u,w),rwp(y,20+A@seed,w))
        result=intensity_statistics(A,y,w,20+A@u)
        self.assertEqual((result["k"],result["intensity_columns"]),(2,3))
        self.assertAlmostEqual(result["gof"]*result["rexp"],history[-1])

    def test_absorption_independent_thresholds(self):
        for ratio,lamp in [(1.7999,"绿灯"),(1.8,"黄灯"),(2.5,"黄灯"),(2.5001,"红灯")]:
            risk=dict(status="normal",mu_ratio=ratio,phases={"A":{"mu_cm_inv":100},"B":{"mu_cm_inv":100*ratio}})
            a,b=lights({"passed":True},4,"none",[],risk,[])
            self.assertEqual((a[0],b[0]),("绿灯",lamp))
        self.assertEqual(lights({"passed":True},0,"none",[],{"status":"single"},[])[1][0],"单相/不适用")

    def test_fit_precedence_and_floor_warning(self):
        single={"status":"single"}
        def a(gap=0,tex="none",weak=(),peaks=(),native=None):
            return lights(native or {"passed":True},gap,tex,weak,single,peaks)[0][0]
        for gap,tex,weak in [(4.001,"none",[]),(0,"adopted_joint",[]),(0,"SH2",[]),(0,"none",["一个方向"]),(-.101,"none",[])]:
            self.assertEqual(a(gap,tex,weak),"黄灯")
        for native in ({"passed":False},{"passed":True,"delta_rwp_pp":.05},
                       {"passed":True,"repeat":{"svd0":1}},{"passed":True,"repeat":{"frozen":["Scale"]}}):
            self.assertEqual(a(native=native),"红灯")
        self.assertEqual(a(gap=5,peaks=[27.5]),"红灯")

    def test_decision_records_keep_rejected_endpoint(self):
        d=Path(mkdtemp())
        try:
            t=Decisions(d)
            t.add("织构","MD","accepted",dict(rwp=9.,gof=2.,rank=3,k=3),"通过","rank",3,3)
            t.add("织构","SH4","baseline",dict(rwp=8.,gof=1.8,rank=4,k=4),"求解")
            t.change("SH4","rejected","负极密度","P_min",-.12,">0")
            rows=json.loads((d/"decision_log.json").read_text(encoding="utf8"))
            with (d/"decision_trace.csv").open(encoding="utf-8-sig") as stream:
                csvrows=list(csv.DictReader(stream))
            self.assertEqual(len(csvrows),len(rows))
            required="step_id stage candidate_name status Rwp GOF rank_vs_vars trigger_param measured_value threshold reason_cn".split()
            self.assertEqual(set(required),set(rows[1]))
            self.assertEqual((rows[1]["Rwp"],rows[1]["measured_value"],csvrows[1]["status"]),(8.,-.12,"rejected"))
        finally:
            (d/"decision_log.json").unlink(missing_ok=True)
            (d/"decision_trace.csv").unlink(missing_ok=True)
            d.rmdir()

    def test_conditional_sh_gate(self):
        self.assertFalse(should_try("layered",7,None,has_md=False))
        for mode,gap,warn,expected in [("powder",12,None,False),("layered",4,None,False),
                ("layered",4.001,None,True),("layered",8,"异常",False)]:
            self.assertEqual(should_try(mode,gap,warn),expected)

    def test_continuous_density_bound(self):
        self.assertGreater(continuous_min("6/mmm",{"C(2,0)":.02},2)["lower_bound"],0)
        bad=continuous_min("6/mmm",{"C(2,0)":-5.},2)
        self.assertLess(bad["sample_min"],0)
        self.assertLess(bad["lower_bound"],bad["sample_min"])


if __name__=="__main__":
    unittest.main()
