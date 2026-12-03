"""Optional browser acceptance: run with Playwright + Chromium and --python <GSAS-II Python>."""
import argparse
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def run(python):
    work = ROOT / "work"
    work.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        root = Path(tmp)
        shutil.copytree(ROOT / "bin", root / "bin")
        env = dict(os.environ, APRXRD_CONFIG_DIR=str(root / "personal"), TMP=str(root), TEMP=str(root),
                   APRXRD_ANALYSIS_ONLY="0", MPLCONFIGDIR=str(root / "mpl"))
        proc = subprocess.Popen([python, "-I", "-B", "-X", "utf8", str(root / "bin/web_ui/server.py"),
                                 "--no-browser", "--port", "0"], cwd=root, env=env)
        try:
            marker = root / ".studio/service.json"
            for _ in range(200):
                if marker.is_file():
                    break
                if proc.poll() is not None:
                    raise RuntimeError("Server exited before startup")
                time.sleep(.05)
            url = "http://127.0.0.1:" + str(json.loads(marker.read_text("utf8"))["port"])
            settings = root / "personal/settings.json"
            with sync_playwright() as driver:
                browser = driver.chromium.launch()
                page = browser.new_page(viewport={"width": 1440, "height": 880})
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(url)
                find = lambda key: page.locator("#" + key)
                expect(find("env")).to_contain_text("GSAS-II 就绪")
                expect(find("runBtn")).to_be_disabled()
                expect(find("phaseList")).to_contain_text("个人库为空")
                blank = settings.read_bytes()
                find("demoBtn").click()
                expect(find("exitExample")).to_be_visible()
                expect(find("qaWelcome")).to_be_hidden()
                expect(find("qaPhase")).to_have_value("")
                find("qaRun").click()
                expect(find("qaStatus")).to_contain_text("1 / 1")
                page.screenshot(path=work / "preview_analysis.png")
                find("qaTextureTab").click()
                expect(find("qaRun")).to_be_disabled()
                page.get_by_text("辐射与预处理", exact=True).click()
                find("qaSource").select_option("co")
                find("exitExample").click()
                expect(find("phaseList")).to_contain_text("个人库为空")
                assert settings.read_bytes() == blank

                def upload(key, name, data):
                    find(key).set_input_files({"name": name, "mimeType": "application/octet-stream", "buffer": data})

                for phase in ("alpha", "beta"):
                    upload("cifs", phase+".cif", ("data_"+phase).encode())
                    expect(find("phaseTree")).to_contain_text(phase)
                page.locator('[data-mode="layered"]').click()
                page.get_by_role("button", name="上移 beta.cif", exact=True).click()
                expect(find("batchPrimary")).to_have_text("beta.cif")
                first = find("phaseList").locator(".phaseCard").first
                first.get_by_text("改名", exact=True).click()
                find("dialogBody").locator("input").fill("第二相模型")
                find("dialogActions").get_by_text("保存").click()
                expect(find("batchPrimary")).to_have_text("第二相模型")
                upload("instFile", "my.instprm", b"#GSAS-II instrument parameter file\nType:PXCR\nLam:1.54\n")
                expect(find("batchInstrument")).to_have_text("my.instprm")
                find("radiation").select_option("mo")
                data = "".join(f"{20+i*.02:.2f} {10+100*math.exp(-((i-100)/8)**2):.6f}\n" for i in range(201))
                upload("patterns", "scan.xy", data.encode())
                expect(find("runBtn")).to_be_enabled(timeout=30000)
                expect(find("infoPoints")).to_have_text("201", timeout=60000)
                page.screenshot(path=work / "preview_refine.png")
                page.reload()
                expect(find("batchPrimary")).to_have_text("第二相模型")
                expect(find("radiation")).to_have_value("mo")
                expect(find("batchInstrument")).to_have_text("my.instprm")
                expect(find("runBtn")).to_be_enabled()
                before = settings.read_bytes()
                find("modeQuick").click()
                find("menuBtn").click()
                find("menuExample").click()
                expect(find("exitExample")).to_be_visible()
                find("qaRun").click()
                expect(find("qaStatus")).to_contain_text("1 / 1")
                find("exitExample").click()
                expect(find("batchPrimary")).to_have_text("第二相模型")
                assert settings.read_bytes() == before
                saved = json.loads(settings.read_text("utf8"))
                primary = saved["selected_ids"][0]
                (root / "personal/library" / primary / "beta.cif").unlink()
                page.reload()
                expect(find("phaseList")).to_contain_text("失联")
                expect(find("runBtn")).to_be_disabled()
                with page.expect_file_chooser() as chooser:
                    find("phaseList").get_by_text("重新定位").click()
                chooser.value.set_files({"name":"restored.cif", "mimeType":"application/octet-stream", "buffer":b"data_beta"})
                expect(find("runBtn")).to_be_enabled()
                expect(find("batchPrimary")).to_have_text("第二相模型")
                assert not errors, errors
                browser.close()
            print("PASS: blank startup, synthetic fit, phase ordering, rename, instrument, reload, isolated demo exit, missing file relocation")
        finally:
            proc.terminate()
            proc.wait(timeout=15)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--python", required=True, help="GSAS-II Python executable")
    run(parser.parse_args().python)
