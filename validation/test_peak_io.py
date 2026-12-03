import math
from pathlib import Path
import struct
import sys
import tempfile
import unittest

import numpy as np

BIN = Path(__file__).resolve().parents[1]/"bin"
sys.path.insert(0,str(BIN))
from peak_analysis.cif_reference import reference
from peak_analysis.pattern_io import read_pattern


class OfflineFiles(unittest.TestCase):
    def test_structure_only_diamond_extinctions_and_aliases(self):
        cif = """data_Si
_space_group_name_H-M_alt 'F d -3 m'
_cell_length_a 5.431(2)
_cell_length_b 5.431
_cell_length_c 5.431
_cell_angle_alpha 90
_cell_angle_beta 90
_cell_angle_gamma 90
loop_
_atom_site_type_symbol _atom_site_fract_x _atom_site_fract_y _atom_site_fract_z
Si 0.125 0.125 0.125
"""
        with tempfile.TemporaryDirectory() as t:
            path=Path(t)/"硅.cif"
            path.write_text(cif,encoding="utf8")
            result=reference(path,1,1.5406,(15,70))
        rows=result["rows"]
        np.testing.assert_allclose([r["two_theta"] for r in rows],[28.442,47.302,56.122,69.129],atol=.012)
        self.assertEqual([r["i0"] for r in rows].index(100),0)
        self.assertIn((0,0,4),rows[-1]["equivalents"])
        self.assertFalse(any(r["overlap"] for r in rows))

    def test_reflection_table_uses_d_and_preserves_i0(self):
        cif = """data_peaks
loop_ _refln_index_h _refln_index_k _refln_index_l _refln_d_spacing _pd_refln_intensity_rel
0 0 1 3.000 100
0 0 2 1.500 25
"""
        with tempfile.TemporaryDirectory() as t:
            path=Path(t)/"标准.cif"
            path.write_text(cif,encoding="utf8")
            for wave in (1.5406,1.78897):
                rows=reference(path,1,wave,(10,100))["rows"]
                self.assertEqual([r["i0"] for r in rows],[100,25])
                self.assertAlmostEqual(rows[0]["two_theta"],math.degrees(2*math.asin(wave/6)))

    def test_supported_text_and_single_scan_raw2(self):
        with tempfile.TemporaryDirectory() as t:
            for ext in ("txt","xy","xye","dat"):
                p=Path(t)/("样品."+ext)
                data=np.column_stack((np.arange(21)+10,np.arange(21)+2,np.ones(21)))
                np.savetxt(p,data)
                x,y=read_pattern(p)
                np.testing.assert_array_equal(y,data[:,1])
            p=Path(t)/"单谱.raw"
            buf=bytearray(288+21*4)
            buf[:4]=b"RAW2"
            struct.pack_into("<i",buf,4,1)
            struct.pack_into("<HH",buf,256,32,21)
            struct.pack_into("<ff",buf,268,1,10)
            struct.pack_into("<21f",buf,288,*data[:,1])
            p.write_bytes(buf)
            x,y=read_pattern(p)
            np.testing.assert_array_equal(x,data[:,0])
            np.testing.assert_array_equal(y,data[:,1])
            p.write_bytes(buf[:-4])
            with self.assertRaises(ValueError):
                read_pattern(p)


if __name__=="__main__":
    unittest.main()
