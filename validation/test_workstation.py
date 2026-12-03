"""Exercise the real loopback API with an isolated workspace and per-user library."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin/web_ui"))
import library
import server
from server import HTTP, Handler, Queue, STATIC
from start import local
from user_store import UserStore, defaults


class WorkstationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory(dir=ROOT)
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)
        for name in ("input_data", "results"):
            (self.folder / name).mkdir()
        self.config = self.folder / "personal"
        self.enter(patch.dict(os.environ, APRXRD_CONFIG_DIR=str(self.config)))
        self.enter(patch.object(library, "ROOT", self.folder))
        self.enter(patch.object(server, "ROOT", self.folder))
        self.start_service()
        self.addCleanup(self.stop_service)

    def enter(self, context):
        context.start()
        self.addCleanup(context.stop)

    def start_service(self):
        self.http = HTTP(("127.0.0.1", 0), Handler)
        self.http.token = "test"
        self.http.runtime = {"available": False}
        self.http.jobs = Queue()
        self.thread = Thread(target=self.http.serve_forever, kwargs={"poll_interval": .02})
        self.thread.start()

    def stop_service(self):
        self.http.shutdown()
        self.thread.join()
        self.http.jobs.stop()
        self.http.server_close()

    def request(self, path, data=None, name=None, relocate=None, status=200):
        headers = {"X-Studio-Token": "test"}
        if name:
            headers["X-Filename"] = quote(name)
        if relocate:
            headers["X-Relocate-Id"] = quote(relocate)
        with_body = data is not None
        if with_body and not isinstance(data, bytes):
            data = json.dumps(data).encode()
        conn = HTTPConnection("127.0.0.1", self.http.server_port, timeout=30)
        try:
            conn.request("POST" if with_body else "GET", path, body=data, headers=headers)
            response = conn.getresponse()
            raw = response.read()
            self.assertEqual(response.status, status, raw[:300])
            if "json" in response.getheader("Content-Type"):
                return json.loads(raw)
            return raw
        finally:
            conn.close()

    def upload(self, name, data, **options):
        return self.request("/api/upload", data, name, status=options.pop("status", 201), **options)

    def test_fresh_install_and_assets(self):
        state = self.request("/api/state")
        self.assertEqual([state[k] for k in ("patterns", "phases", "instruments", "history")], [[], [], [], []])
        self.assertEqual(json.loads((self.config / "settings.json").read_text("utf8")), defaults())
        self.assertFalse((self.config / "library").exists())
        for url in STATIC:
            self.assertTrue(self.request(url), url)
        self.assertEqual(self.request("/favicon.ico"), self.request("/aprxrd.ico"))
        self.assertIn(b"/avatar-256.png", self.request("/"))
        with self.assertRaises(library.Problem):
            library.job_spec({"patterns": [], "phases": []})

    def test_order_and_settings_survive_restart_and_resolve_at_engine_entry(self):
        pattern = self.upload("scan.xy", b"20 2\n")["id"]
        ids = [self.upload(name, b"data_model")["id"] for name in ("A.cif", "B.cif", "C.cif")]
        instrument = self.upload("lab.instprm", b"Type:PXCR")["id"]
        self.request("/api/library/rename", {"id": ids[0], "name": "主样品"})
        order = [ids[2], ids[0], ids[1]]
        params = dict(mode="layered", radiation="co", instrument=instrument)
        radiation = dict(source="custom", wave=1.1, wave2=1.2)
        self.request("/api/settings", dict(selected_ids=order, last_params=params, quick_radiation=radiation))
        self.stop_service()
        self.start_service()
        state = self.request("/api/state")
        saved = state["settings"]
        self.assertEqual(saved["recent"], [pattern])
        self.assertEqual(saved["last_params"], params)
        self.assertEqual(saved["preferences"]["quick_radiation"], radiation)
        self.assertEqual(saved["selected_ids"], order)
        self.assertEqual(state["phases"][0]["name"], "主样品")
        job = library.job_spec(dict(patterns=[pattern], phases=saved["selected_ids"], **saved["last_params"]))
        self.assertEqual([local(key, {".cif"}).name for key in job["phases"]], ["C.cif", "A.cif", "B.cif"])
        self.assertEqual(local(job["instrument"], {".instprm"}).read_bytes(), b"Type:PXCR")
        self.assertEqual(state["phases"][0]["sha256"], hashlib.sha256(b"data_model").hexdigest())
        self.request("/api/library/delete", {"id": ids[0]})
        self.request("/api/library/delete", {"id": instrument})
        self.assertEqual(self.request("/api/state")["settings"]["selected_ids"], [ids[2], ids[1]])
        self.assertFalse((self.config / "library" / ids[0]).exists())
        self.assertEqual(self.request("/api/state")["settings"]["last_params"]["instrument"], "")

    def test_missing_and_changed_files_can_relocate_without_losing_identity(self):
        scan = self.upload("scan.xy", b"20 2\n")["id"]
        phase = self.upload("file.cif", b"data_1")["id"]
        inst = self.upload("powder.instprm", b"Type:PXCR")["id"]
        self.request("/api/settings", dict(selected_ids=[phase], last_params={"instrument": inst}))
        local(phase, {".cif"}).unlink()
        local(inst, {".instprm"}).write_bytes(b"wrong")
        (self.folder / scan).unlink()
        state = self.request("/api/state")
        self.assertFalse(state["phases"][0]["available"])
        self.assertFalse(state["instruments"][0]["available"])
        self.assertEqual(state["settings"]["selected_ids"], [phase])
        self.assertEqual(state["settings"]["recent"], [scan])
        self.upload("moved.xy", b"20 2\n", relocate=scan)
        with self.assertRaises(library.Problem):
            library.job_spec(dict(patterns=[scan], phases=[phase], mode="layered"))
        self.upload("wrong.cif", b"data_2", relocate=phase, status=400)
        self.upload("newname.cif", b"data_1", relocate=phase)
        self.upload("calibrated.instprm", b"Type:PXCR", relocate=inst)
        state = self.request("/api/state")
        self.assertEqual(state["phases"][0]["original_name"], "file.cif")
        self.assertTrue(state["phases"][0]["available"] and state["instruments"][0]["available"])
        self.assertEqual(state["patterns"][0]["id"], scan)

    def test_manual_synthetic_example_runs_fit_and_leaves_settings_byte_identical(self):
        phase = self.upload("saved.cif", b"data_a")["id"]
        self.request("/api/settings", dict(selected_ids=[phase], last_params=dict(mode="layered", radiation="mo")))
        state = self.request("/api/state")
        settings = self.config / "settings.json"
        before = settings.read_bytes()
        demo = self.request("/api/example", {})
        self.assertTrue(demo["temporary"])
        key = demo["pattern"]["id"]
        data = self.request("/api/analysis/pattern", {"id": key})
        self.assertEqual(len(data["x"]), 3501)
        result = self.request("/api/analysis/fit", dict(samples=[{"id": key}], roi=[31.4, 32.6]))
        self.assertTrue(result["rows"][0]["ok"])
        self.assertAlmostEqual(result["rows"][0]["center"], 32, places=3)
        with self.assertRaises(library.Problem):
            library.job_spec(dict(patterns=[key], phases=[phase], mode="layered"))
        self.assertEqual(self.request("/api/state"), state)
        self.assertEqual(settings.read_bytes(), before)
        self.assertFalse(list((self.folder / "input_data").iterdir()))

    def test_library_reference_in_analysis_only_mode(self):
        table = (b"data_generic\nloop_\n_refln_index_h\n_refln_index_k\n_refln_index_l\n"
                 b"_refln_d_spacing\n_pd_refln_intensity_rel\n0 0 1 3.0 100\n0 0 2 1.5 25\n")
        phase = self.upload("reference.cif", table)["id"]
        data = self.request("/api/analysis/reference", {"id": phase, "range": [10, 100]})
        self.assertEqual([r["i0"] for r in data["rows"]], [100, 25])
        local(phase, {".cif"}).unlink()
        self.request("/api/analysis/reference", {"id": phase}, status=409)

    def test_atomic_failure_and_concurrent_writers(self):
        before = UserStore().snapshot()
        with patch("pathlib.Path.replace", side_effect=OSError("disk full")), self.assertRaises(OSError):
            UserStore().configure({"last_params": {"mode": "layered"}})
        self.assertEqual(UserStore().snapshot(), before)
        self.assertFalse(list(self.config.glob("*.tmp")))
        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(lambda i: self.upload(f"phase{i}.cif", b"data_test"), range(8)))
        self.assertEqual(len(self.request("/api/state")["phases"]), 8)
        self.request("/api/settings", {"selected_ids": ["unknown"]}, status=404)

    @unittest.skipUnless(shutil.which("node"), "Node.js unavailable")
    def test_javascript_syntax(self):
        for path in sorted((ROOT / "bin/web_ui").glob("*.js")):
            with self.subTest(file=path.name):
                subprocess.run(["node", "--check", str(path)], check=True)


if __name__ == "__main__":
    unittest.main()
