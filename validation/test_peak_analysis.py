"""Independent local peak-analysis regressions; run with the GSAS-II Python."""
import json
import math
from pathlib import Path
import sys
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
from peak_analysis import fit_peak, orientation, rachinger, relative_shifts


class PeakTests(unittest.TestCase):
    def setUp(self):
        self.x = np.arange(24., 33., .01)
        self.width = .27

    def profile(self, x, center):
        z = (x-center)/self.width
        g = math.sqrt(4*math.log(2)/math.pi)*np.exp(-4*math.log(2)*z*z)
        l = 2/math.pi/(1+4*z*z)
        return 170*(.65*g+.35*l)/self.width

    def fit(self, center):
        x=self.x
        return fit_peak(x, 64+.8*x+self.profile(x,center), (27,30))

    def test_joint_linear_background_area_fwhm_and_scherrer(self):
        r = self.fit(28.38)
        self.assertTrue(r["ok"],r["reason"])
        self.assertLess(abs(r["center"]-28.38),.005)
        self.assertLess(abs(r["fwhm"]/self.width-1),.02)
        self.assertAlmostEqual(r["area"],170.,places=4)
        self.assertGreater(r["r_squared"],.9999)
        self.assertAlmostEqual(r["background_slope"],.8,places=5)
        self.assertTrue(r["apparent"])
        th=math.radians(28.38/2)
        self.assertAlmostEqual(r["d_angstrom"],1.5406/(2*math.sin(th)),places=6)
        self.assertAlmostEqual(r["scherrer_nm"],.9*1.5406/(10*math.radians(.27)*math.cos(th)),places=5)
        np.testing.assert_allclose(r["curve"]["calculated"],r["curve"]["observed"],atol=1e-6)

    def test_gaussian_instrument_correction_and_unresolved_sample(self):
        y=100+self.profile(self.x,28.38)
        r=fit_peak(self.x,y,(27,30),instrument_fwhm=.17)
        self.assertTrue(r["ok"],r["reason"]); self.assertFalse(r["apparent"])
        self.assertAlmostEqual(r["corrected_fwhm"],math.sqrt(.27**2-.17**2),places=6)
        unresolved=fit_peak(self.x,y,(27,30),instrument_fwhm=.32)
        self.assertTrue(unresolved["ok"]); self.assertIsNone(unresolved["scherrer_nm"])
        self.assertTrue(unresolved["warnings"])

    def test_signed_offsets_to_first_or_theory(self):
        rows=[self.fit(center) for center in (28.38,28.53,28.18)]
        np.testing.assert_allclose([r["delta_2theta"] for r in relative_shifts(rows)],[0,.15,-.20],atol=.005)
        self.assertAlmostEqual(relative_shifts(rows,28.40)[0]["delta_2theta"],-.02,places=5)
        self.assertIsNone(relative_shifts([{"ok":False},rows[1]])[1]["delta_2theta"])
        self.assertIsNone(rows[0]["delta_2theta"])

    def test_high_angle_ka_doublet(self):
        # Construct Kα₂ by the Bragg-law angle mapping, not by calling the inverse algorithm.
        x=np.arange(101.,109.0001,.008)
        c=105.3;w=.35;a,b=1.5406,1.5444
        source_angle=np.rad2deg(2*np.arcsin(a/b*np.sin(np.deg2rad(x/2))))
        g=lambda angle: 400*np.exp(-4*np.log(2)*((angle-c)/w)**2)
        y=89+1.15*(x-c)+g(x)+.5*g(source_angle)
        raw=fit_peak(x,y,(103.8,107.1))
        stripped=fit_peak(x,y,(103.8,107.1),strip_ka2=True)
        self.assertTrue(raw["ok"],raw["reason"]);self.assertTrue(stripped["ok"],stripped["reason"])
        self.assertLess(abs(stripped["center"]-c),abs(raw["center"]-c))
        self.assertLess(stripped["fwhm"],raw["fwhm"])
        self.assertLess(abs(stripped["center"]-c),.005)
        self.assertLess(abs(stripped["fwhm"]/w-1),.02)
        np.testing.assert_array_equal(stripped["curve"]["observed"],y[(x>=103.8-1e-10)&(x<=107.1+1e-10)])
        np.testing.assert_array_equal(stripped["curve"]["corrected"],
            rachinger(x,y,a,b,.5)[(x>=103.8-1e-10)&(x<=107.1+1e-10)])

    def test_coarse_irregular_grid_and_negative_stripped_counts(self):
        x=np.array([0.,1.5,2.1,4.2,5.,6.99,8.7,10.])
        truth=np.array([0.,4.,2.,-2.,18.,1.,0.,0.])
        a,b=1.5406,1.5444
        earlier=2*np.rad2deg(np.arcsin(a/b*np.sin(np.deg2rad(x/2))))
        y=truth+.5*np.interp(earlier,x,truth,left=0.)
        np.testing.assert_allclose(rachinger(x,y),truth,atol=2e-13)
        np.testing.assert_array_equal(rachinger(x,y,ratio=0.),y)
        with self.assertRaises(ValueError): rachinger(x,y,lambda1=2.,lambda2=1.)

    def test_invalid_inputs_result_is_json_safe(self):
        for x,y,region in [(self.x,5+2*self.x,(27,30)), (self.x,np.ones(len(self.x)),(27,30)),
                           (self.x,self.profile(self.x,28.38),(21,28.5)),
                           ([1,1,2],[2,3,4],(1,2)), ([1,2,3],[1,np.nan,2],(1,2))]:
            r=fit_peak(x,y,region);self.assertFalse(r["ok"]);self.assertTrue(r["reason"])
            json.dumps(r,allow_nan=False)


class OrientationTests(unittest.TestCase):
    def setUp(self):
        self.x = np.arange(20.,60.001,.01)
        self.rows = [dict(h=h,k=k,l=l,two_theta=c,i0=i,roi=[c-.8,c+.8])
                     for h,k,l,c,i in [(0,0,2,25.,100.),(1,0,0,35.,80.),(1,1,0,45.,40.),(0,0,4,55.,30.)]]

    def measured(self,multipliers):
        # Identical compact peak shapes centred in separate affine-background windows.
        y=49+.41*self.x
        for r,gain in zip(self.rows,multipliers):
            distance=abs(self.x-r["two_theta"])/.26
            y+=r["i0"]*gain*np.maximum(0,1-distance)
        return y

    def test_random_reference_and_oriented_limit_for_both_modes(self):
        for method in ("area","height"):
            rnd=orientation(self.x,self.measured([1]*4),self.rows,(20,60),method=method)
            self.assertTrue(rnd["ok"],rnd["reason"])
            self.assertAlmostEqual(rnd["p0"],130/250,places=11);self.assertAlmostEqual(rnd["f"],0,places=10)
            np.testing.assert_allclose([r["tc"] for r in rnd["rows"]],1,atol=1e-10)
            orient=orientation(self.x,self.measured([1,0,0,1]),self.rows,(20,60),method=method)
            self.assertAlmostEqual(orient["f"],1.,places=10)
            self.assertIsNone(self.rows[0].get("intensity"))
            self.assertAlmostEqual(rnd["rows"][0]["intensity"],26 if method=="area" else 100,places=8)

    def test_manual_line_family_equivalents_selected_tc_and_negative_f(self):
        rows=[dict(r,tc_selected=i!=3) for i,r in enumerate(self.rows)]
        rows[1]["equivalents"]=[[0,1,0],[-1,0,0]]
        for family,indices in [("manual",[[0,-1,0]]),("0k0",[]),("h00",[])]:
            r=orientation(self.x,self.measured([1,0,1,1]),rows,(20,60),family=family,explicit_hkls=indices)
            self.assertTrue(r["ok"],r["reason"]);self.assertEqual(r["tc_n"],3)
            self.assertEqual([v["target"] for v in r["rows"]],[False,True,False,False])
            self.assertLess(r["f"],0);self.assertIsNone(r["rows"][-1]["tc"])

    def test_unusable_reference_peaks_and_zero_total_do_not_fabricate(self):
        y=self.measured([1]*4)
        for invalid in [None,float("nan"),0]:
            rr=[dict(r) for r in self.rows];rr[1]["i0"]=invalid
            res=orientation(self.x,y,rr,(20,60))
            self.assertIsNone(res["rows"][0]["tc"]);self.assertTrue(res["tc_reason"])
            json.dumps(res,allow_nan=False)
        all_zero=orientation(self.x,49+.41*self.x,self.rows,(20,60))
        self.assertIsNone(all_zero["f"]);self.assertEqual(all_zero["tc_n"],0)
        edge=orientation(self.x,y,self.rows,(24.8,52.))
        self.assertFalse(edge["rows"][0]["ok"]);self.assertIsNone(edge["f"])
        only_target=orientation(self.x,y,self.rows,(23,27));self.assertIsNone(only_target["f"])

    def test_overlapping_or_degenerate_lines_excluded_on_both_sides(self):
        rr=[dict(r) for r in self.rows];rr[1]["overlap"]=True
        res=orientation(self.x,self.measured([1]*4),rr,(20,60))
        self.assertEqual(res["n"],3);self.assertEqual(res["tc_n"],3)
        self.assertAlmostEqual(res["p0"],130/170);self.assertAlmostEqual(res["f"],0)
        self.assertTrue(res["excluded"]);self.assertTrue(res["rows"][1]["reason"])
        np.testing.assert_allclose([r["tc"] for r in res["rows"] if r["ok"]],1.)


if __name__=="__main__":
    unittest.main()
