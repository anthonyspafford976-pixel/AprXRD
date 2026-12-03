"""Run with the GSAS-II Python. Optionally verify a complete sample results directory."""
import base64
import csv
import hashlib
import json
from pathlib import Path
import re
import sys
import unittest
from unittest.mock import Mock, mock_open, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"bin"))
sys.path.insert(1,str(Path(__file__).resolve().parent))
from start import environment
environment()
import numpy as np
from GSASII import GSASIIscriptable as G
from report import unindexed
from test_xrd_v11 import V11Tests
from xrd_texture_recovery import admission, fixed_r_grid
import xrd_texture_recovery as recovery


class RuleTests(unittest.TestCase):
    def test_boundaries(self):
        self.assertFalse(admission(20,{"ok":True,"f":.019,"rwp":18}))
        self.assertTrue(admission(20,{"ok":True,"f":.02,"rwp":19.7}))
        self.assertIn(.15,fixed_r_grid(.25))

    def test_unindexed_peak_separation(self):
        x=np.arange(10,20,.02)
        y=40+500*np.exp(-.5*((x-15)/.09)**2)
        args=(x,y,1/y,np.full_like(y,40),np.full_like(y,40))
        self.assertEqual(len(unindexed(*args,np.array([12.]),np.array([.2]))),1)
        self.assertEqual(unindexed(*args,np.array([15.]),np.array([.2])),[])

    def test_rank_recovery_and_drift_rollback(self):
        single = Path("single.gpx")
        for drift,adopt in [(.001,True),(.051,False)]:
            h = Mock(id=0)
            h.name = "powder"
            p = Mock(id=0)
            p.data = {"Histograms":{"powder":{"Pref.Ori.":["MD",.35,True]}}}
            def project(filename):
                g = Mock(filename=Path(filename))
                g.phase.return_value,g.histogram.return_value = p,h
                g.histograms.return_value = [h]
                return g
            def check(g,r,k):
                if r is None:
                    raise recovery.TrialFailure("rank","synthetic singular joint solution")
                delta = drift if g.filename.stem.endswith("_reopen") else 0.
                return dict(rwp=9+abs(r-.15)+delta,r=r,f=.25,r_active=False,k=k)
            with (patch.object(Path,"mkdir"),patch.object(Path,"open",mock_open()),
                  patch.object(Path,"write_text"),patch.object(recovery.shutil,"copyfile"),
                  patch.object(recovery,"update_section"),patch.object(recovery,"setup_pair"),
                  patch.object(recovery,"native_metrics",return_value=dict(k=3,rwp=10.,variables=["0:0:MD"])),
                  patch.object(recovery,"check_pair",side_effect=check)):
                path,receipt=recovery.recover_texture(project,single,Path("trial"))
            self.assertEqual(receipt["grid_trigger"],"rank_or_bound")
            self.assertEqual(path!=single,adopt)


def verify(folder):
    get=lambda n:json.loads((folder/n).read_text(encoding="utf8"))
    summary=get("summary.json")
    native=get("native.json")
    target=folder/"final.gpx"
    digest=hashlib.sha256(target.read_bytes()).hexdigest()
    assert digest==native["copy_sha256"]==native["source_sha256"]
    assert native["passed"] and abs(native["delta_rwp_pp"])<.05
    g=G.G2Project(str(target))
    h=g.histogram(0)
    m=summary["final"]
    assert m["k"]==m["rank"]>1 and m["converged"] and not m["frozen"] and m["svd0"]==0
    assert native["repeat"]["variables"]==m["variables"] and native["repeat"]["rank"]==m["rank"]
    data=np.genfromtxt(folder/"origin_profile.csv",names=True,delimiter=",")
    x,y,yc,b,d,w=[data[n] for n in data.dtype.names]
    for key,arr in [("x",x),("yobs",y),("ycalc",yc),("background",b),("yweight",w)]:
        np.testing.assert_allclose(h.getdata(key),arr,rtol=1e-10,atol=1e-8)
    np.testing.assert_allclose(d,y-yc,rtol=1e-9,atol=1e-6)
    n=int(np.count_nonzero(w>0))
    assert n==m["N"] and len(g.data["Covariance"]["data"]["varyList"])==m["k"]
    ss=np.sum(w*d**2)
    np.testing.assert_allclose([100*np.sqrt(ss/np.sum(w*y*y)),np.sqrt(ss/(n-m["k"]))],
                               [m["rwp"],m["gof"]],rtol=1e-8)
    for name in ("tier0_lebail","matched_lebail"):
        lb=G.G2Project(str(folder/(name+".gpx")))
        bh=lb.histogram(0)
        for key in ("x","yobs","yweight"):
            np.testing.assert_array_equal(h.getdata(key),bh.getdata(key))
        assert all(p.data["Histograms"][bh.name]["LeBail"] for p in lb.phases())
    assert all(not p.data["Histograms"][h.name]["LeBail"] for p in g.phases())
    html=(folder/"体检报告.html").read_text(encoding="utf8")
    inline=re.search(r'src="data:image/png;base64,([^"]+)"',html).group(1)
    assert base64.b64decode(inline,validate=True)==(folder/"final_fit.png").read_bytes()
    assert summary["fit_lamp"] in html and summary["quant_lamp"] in html
    assert "http://" not in html and "https://" not in html
    matched=summary["matched_lebail"]
    assert matched["iterations"]>=30 and abs(matched["delta_last_pp"])<.01
    assert abs(matched["native_forward_difference_pp"])<.001
    if matched["rwp"]>m["rwp"]+.1:assert matched["warning"] in html
    trace=get("decision_log.json")
    with (folder/"decision_trace.csv").open(encoding="utf-8-sig") as stream:
        csvrows=list(csv.DictReader(stream))
    assert len(trace)==len(csvrows) and all(r["step_id"]==i for i,r in enumerate(trace,1))
    assert all(r["candidate_name"]==c["candidate_name"] and r["status"]==c["status"] for r,c in zip(trace,csvrows))
    assert all(r["reason_cn"] and r["trigger_param"] is not None and r["threshold"] is not None
               for r in trace if r["status"] in ("rollback","rejected"))
    assert len([r for r in trace if r["candidate_name"] in ("SH2","SH4")])==2*summary["sh_triggered"]
    for item in summary["physical"].values():
        assert len(item["esd"])==7 and all(v>=0 for v in item["esd"])
        assert len(summary["physical"])==1 or item["wt_esd"]>0
    assert abs(sum(i["wt_pct"] for i in summary["physical"].values())-100)<1e-6
    blocks=re.findall(r"^data_(\S+)",(folder/"final.cif").read_text(encoding="utf8"),re.M)
    assert len(set(blocks))==len(blocks)==len(g.phases())-int(summary["texture"].startswith("adopted"))
    with (folder/"origin_hkl.csv").open(encoding="utf-8-sig") as f:
        rows=list(csv.DictReader(f))
    assert {r["phase"] for r in rows}=={p.name for p in g.phases()}
    assert (folder/"final.lst").stat().st_size>500 and (folder/"RISK_AND_CAVEATS.md").stat().st_size>100
    print(folder.name,summary["lamp"],m["N"],m["k"],"OK")


if __name__=="__main__":
    suite=unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromTestCase(c) for c in (RuleTests,V11Tests))
    if not unittest.TextTestRunner().run(suite).wasSuccessful():
        sys.exit(1)
    for arg in sys.argv[1:]:
        verify(Path(arg))
