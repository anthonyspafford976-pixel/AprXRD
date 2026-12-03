"""Run the local workbench in a dedicated Windows app window."""
import ctypes
from ctypes import wintypes
from contextlib import contextmanager
import hashlib
import json
import msvcrt
import os
from pathlib import Path
import subprocess
import sys
import time
import traceback
from urllib.request import build_opener, ProxyHandler, Request
import webbrowser


UI = Path(__file__).resolve().parent
ROOT = UI.parents[1]
STUDIO = ROOT / ".studio"
MARKER = STUDIO / "service.json"
WINDOW = STUDIO / "desktop-window.json"
LOCAL_HTTP = build_opener(ProxyHandler({}))
USER = ctypes.WinDLL("user32", use_last_error=True)
ENUM = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
USER.EnumWindows.argtypes = (ENUM, wintypes.LPARAM)
USER.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
USER.IsWindowVisible.argtypes = USER.IsWindow.argtypes = USER.IsIconic.argtypes = (wintypes.HWND,)
USER.GetClassNameW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
USER.ShowWindowAsync.argtypes = (wintypes.HWND, ctypes.c_int)
USER.SetForegroundWindow.argtypes = (wintypes.HWND,)
USER.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
USER.MessageBoxW.argtypes = (wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT)


def message(text, flags=0x10):
    return USER.MessageBoxW(None, text, "AprXRD", flags | 0x10000)


@contextmanager
def desktop_lock():
    with (STUDIO / "desktop.lock").open("a+b") as handle:
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            yield False
            return
        try:
            yield True
        finally:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


def read_marker(path):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}


def matching_windows(pid):
    """Only consider top-level Chromium windows belonging to this private browser."""
    found = []

    @ENUM
    def visit(hwnd, _):
        if USER.IsWindowVisible(hwnd):
            owner = wintypes.DWORD()
            USER.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
            if owner.value == pid:
                kind = ctypes.create_unicode_buffer(96)
                USER.GetClassNameW(hwnd, kind, len(kind))
                if kind.value == "Chrome_WidgetWin_1":
                    found.append(hwnd)
        return True

    USER.EnumWindows(visit, 0)
    return found


def focus_existing():
    for _ in range(100):
        pid = read_marker(WINDOW).get("pid")
        windows = matching_windows(pid) if pid else []
        if windows:
            hwnd = windows[0]
            if USER.IsIconic(hwnd):
                USER.ShowWindowAsync(hwnd, 9)
            USER.SetForegroundWindow(hwnd)
            return
        time.sleep(0.1)


def edge_program():
    for key in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        base = os.environ.get(key)
        if base:
            path = Path(base) / "Microsoft/Edge/Application/msedge.exe"
            if path.is_file():
                return path
    return None


def api(url, endpoint, token=None):
    req = Request(url + endpoint, data=b"{}" if token else None)
    if token:
        req.add_header("Content-Type", "application/json")
        req.add_header("X-Studio-Token", token)
    with LOCAL_HTTP.open(req, timeout=4) as response:
        return json.load(response)


def start_service():
    exe = Path(sys.executable).with_name("python.exe")
    # A normal python.exe with a redirected console also records startup failures.
    with (STUDIO / "service.log").open("ab", buffering=0) as log:
        proc = subprocess.Popen(
            [str(exe), "-I", "-B", "-u", str(UI / "server.py"), "--no-browser"],
            cwd=ROOT, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    for _ in range(150):
        marker = read_marker(MARKER)
        port = marker.get("port")
        if isinstance(port, int) and 0 < port < 65536:
            # An existing server keeps ownership when this helper exits with code 0.
            if marker.get("pid") == proc.pid or proc.poll() == 0:
                url = f"http://127.0.0.1:{port}/"
                try:
                    token = api(url, "api/state")["token"]
                    return proc, marker, url, token
                except (OSError, KeyError, ValueError):
                    pass
        if proc.poll() not in (None, 0):
            break
        time.sleep(0.1)
    if proc.poll() is None:
        proc.terminate()
        proc.wait()
    raise RuntimeError("本地服务未能启动。详情见 .studio/service.log。")


def stop_service(proc, marker, url, token):
    if proc.pid != marker["pid"] or proc.poll() is not None:
        return
    try:
        api(url, "api/shutdown", token)
    except (OSError, ValueError):
        pass
    try:
        proc.wait(timeout=12)
    except subprocess.TimeoutExpired:
        proc.terminate()
        proc.wait()


def private_profile():
    key = hashlib.sha256(os.fsencode(str(ROOT).casefold())).hexdigest()[:16]
    return Path(os.environ["LOCALAPPDATA"]) / "AprXRD" / key


def private_pid(path):
    # Edge may hand a window to a surviving process for the same user-data-dir.
    # A prior pid is accepted only for this private profile and while still alive.
    old = read_marker(path)
    pid = old.get("pid")
    birth = old.get("birth")
    if isinstance(pid, int) and birth and started_at(pid) == birth:
        return pid
    return None


def started_at(pid):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.GetProcessTimes.argtypes = (wintypes.HANDLE,) + (ctypes.POINTER(wintypes.FILETIME),) * 4
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle:
        return None
    try:
        stamps = [wintypes.FILETIME() for _ in range(4)]
        if kernel.GetProcessTimes(handle, *(ctypes.byref(s) for s in stamps)):
            return stamps[0].dwLowDateTime | (stamps[0].dwHighDateTime << 32)
        return None
    finally:
        kernel.CloseHandle(handle)


def show_app(edge, url, service_pid):
    profile = private_profile()
    profile.mkdir(parents=True, exist_ok=True)
    owner_file = profile / "aprxrd-owner.json"
    prior = private_pid(owner_file)
    args = [
        str(edge), "--user-data-dir=" + str(profile), "--app=" + url,
        "--no-first-run", "--no-default-browser-check", "--disable-background-mode",
        "--disable-sync", "--disable-background-networking",
        "--window-size=1500,920",
    ]
    try:
        browser = subprocess.Popen(args, cwd=ROOT)
    except OSError:
        return "fallback"
    deadline = time.monotonic() + 40
    owner = None
    while time.monotonic() < deadline:
        for pid in (browser.pid, prior):
            if pid and matching_windows(pid):
                owner = pid
                break
        if owner:
            break
        if read_marker(MARKER).get("pid") != service_pid:
            return "shutdown"
        if browser.poll() is not None and not prior:
            break
        time.sleep(0.12)
    if not owner:
        return "fallback"
    owner_file.write_text(json.dumps({"pid": owner, "birth": started_at(owner)}), encoding="utf-8")
    WINDOW.write_text(json.dumps({"pid": owner}), encoding="utf-8")
    gone = 0
    while gone < 3:
        windows = matching_windows(owner)
        if read_marker(MARKER).get("pid") != service_pid:
            for hwnd in windows:
                USER.PostMessageW(hwnd, 0x10, 0, 0)
            return "shutdown"
        gone = 0 if windows else gone + 1
        time.sleep(0.3)
    return "closed"


def main():
    STUDIO.mkdir(exist_ok=True)
    with desktop_lock() as owned:
        if not owned:
            focus_existing()
            return
        WINDOW.unlink(missing_ok=True)
        proc, marker, url, token = start_service()
        browser_owns_lifecycle = True
        try:
            edge = edge_program()
            while True:
                outcome = show_app(edge, url, marker["pid"]) if edge else "fallback"
                if outcome == "fallback":
                    if not webbrowser.open(url):
                        raise RuntimeError("未能打开本地浏览器窗口。")
                    # The browser can share tabs with other applications. Its explicit
                    # shutdown action now owns the service lifecycle.
                    browser_owns_lifecycle = False
                    return
                if outcome == "shutdown":
                    return
                try:
                    status = api(url, "api/status")
                except OSError:
                    if proc.poll() is not None or read_marker(MARKER) != marker:
                        return
                    raise
                if status["state"] not in ("running", "queued", "stopping"):
                    return
                if message("精修仍在运行。是否中止任务并退出？\n选择“否”返回工作台。", 0x134) == 6:
                    return
        finally:
            WINDOW.unlink(missing_ok=True)
            if browser_owns_lifecycle:
                stop_service(proc, marker, url, token)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        try:
            with (STUDIO / "desktop.log").open("a", encoding="utf-8") as stream:
                traceback.print_exc(file=stream)
        finally:
            message(str(exc))
