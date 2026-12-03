"""Per-user, content-verified CIF and instrument library and workstation settings."""
from contextlib import contextmanager
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import threading
import uuid

RADIATION = {"", "cu", "co", "mo", "cr", "fe"}
TYPES = {".cif": "phase", ".instprm": "instrument"}
LOCK = threading.RLock()


class Problem(ValueError):
    def __init__(self, message, code=400):
        super().__init__(message)
        self.code = code


def reserved(name):
    if hasattr(os.path, "isreserved"):
        return os.path.isreserved(name)
    stem = name.partition(".")[0].rstrip().upper()
    return bool(re.fullmatch(r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³]", stem))


def name_ok(name):
    if (not isinstance(name, str) or not 1 <= len(name) <= 190
            or name != name.rstrip(" .") or reserved(name)
            or any(ord(c) < 32 or c in '<>:"/\\|?*' for c in name)):
        raise Problem("文件名无效。")
    return name


def defaults():
    return dict(schema_version=1, library=[], selected_ids=[], last_params={}, preferences={}, recent=[])


def digest(path):
    with path.open("rb") as stream:
        result = hashlib.sha256()
        for block in iter(lambda: stream.read(256 * 1024), b""):
            result.update(block)
        return result.hexdigest()


@lru_cache(maxsize=256)
def checked_digest(path, stat_key):
    return digest(path)


class UserStore:
    def __init__(self):
        default = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local/share") / "AprXRD"
        self.root = Path(os.environ.get("APRXRD_CONFIG_DIR") or default).resolve()
        self.settings = self.root / "settings.json"

    def _save(self, contents):
        with tempfile.NamedTemporaryFile(dir=self.root, mode="w", encoding="utf8",
                                         suffix=".tmp", delete=False) as out:
            tmp = Path(out.name)
            try:
                out.write(contents)
                out.flush()
                os.fsync(out.fileno())
            except BaseException:
                out.close()
                tmp.unlink(missing_ok=True)
                raise
        try:
            tmp.replace(self.settings)
        finally:
            tmp.unlink(missing_ok=True)

    @contextmanager
    def transaction(self):
        """Serialize read/modify/replace across threads and workstation processes."""
        with LOCK:
            self.root.mkdir(parents=True, exist_ok=True)
            with (self.root / ".settings.lock").open("a+b") as lock:
                if os.name == "nt":
                    import msvcrt
                    lock.seek(0)
                    msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
                else:
                    import fcntl
                    fcntl.flock(lock, fcntl.LOCK_EX)
                try:
                    try:
                        previous = self.settings.read_text(encoding="utf-8")
                    except FileNotFoundError:
                        previous = ""
                    state = json.loads(previous) if previous else defaults()
                    if (not isinstance(state, dict) or state.get("schema_version") != 1
                            or any(not isinstance(state.get(k), type(v)) for k, v in defaults().items())):
                        raise Problem("个人配置格式或版本无法识别。请检查 " + str(self.settings))
                    yield state
                    current = json.dumps(state, ensure_ascii=False, indent=2)
                    if previous != current:
                        self._save(current)
                finally:
                    if os.name == "nt":
                        lock.seek(0)
                        msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)

    def path(self, row):
        if not re.fullmatch("[0-9a-f]{32}", row["id"]):
            raise Problem("个人库编号无效。")
        name = name_ok(row["original_name"])
        if TYPES.get(Path(name).suffix.lower()) != row["kind"]:
            raise Problem("个人库文件类型无效。")
        p = self.root / "library" / row["id"] / name
        if p.resolve() != p:
            raise Problem("个人库路径已更改。")
        return p

    @staticmethod
    def find(state, identifier):
        for row in state["library"]:
            if row["id"] == identifier:
                return row
        raise Problem("个人库条目不存在。", 404)

    def valid(self, row):
        try:
            p = self.path(row)
            stat = p.stat()
            return p.is_file() and checked_digest(p, (stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)) == row["sha256"]
        except (OSError, ValueError):
            return False

    def snapshot(self):
        with self.transaction() as state:
            return {**state, "library": [dict(row, available=self.valid(row)) for row in state["library"]]}

    def resolve(self, identifier, kind):
        with self.transaction() as state:
            row = self.find(state, identifier)
            if row["kind"] != kind or not self.valid(row):
                raise Problem("库文件失联或校验失败，请重新定位：" + row["name"], 409)
            return self.path(row)

    def import_file(self, source, filename, identifier=None):
        filename = name_ok(filename)
        kind = TYPES.get(Path(filename).suffix.lower())
        if not kind:
            raise Problem("请选择 CIF 或 .instprm 文件。")
        sha = digest(source)
        fresh = identifier is None
        target = None
        try:
            with self.transaction() as state:
                if fresh:
                    row = dict(id=uuid.uuid4().hex, kind=kind, name=filename, original_name=filename, sha256=sha)
                    state["library"].append(row)
                else:
                    row = self.find(state, identifier)
                    if kind != row["kind"] or sha != row["sha256"]:
                        raise Problem("所选文件与原文件的类型或 SHA-256 不匹配。")
                target = self.path(row)
                target.parent.mkdir(parents=True, exist_ok=True)
                with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as out:
                    tmp = Path(out.name)
                try:
                    shutil.copyfile(source, tmp)
                    if digest(tmp) != sha:
                        raise Problem("导入时文件发生变化，请重试。")
                    tmp.replace(target)
                finally:
                    tmp.unlink(missing_ok=True)
            return dict(row, available=True)
        except Exception:
            if fresh and target and target.parent.is_dir():
                target.unlink(missing_ok=True)
                target.parent.rmdir()
            raise

    def rename(self, identifier, name):
        with self.transaction() as state:
            self.find(state, identifier)["name"] = name_ok(name)

    def remove(self, identifier):
        with self.transaction() as state:
            row = self.find(state, identifier)
            target = self.path(row)
            state["library"].remove(row)
            state["selected_ids"] = [key for key in state["selected_ids"] if key != identifier]
            if state["last_params"].get("instrument") == identifier:
                state["last_params"]["instrument"] = ""
        target.unlink(missing_ok=True)
        if target.parent.is_dir() and not any(target.parent.iterdir()):
            target.parent.rmdir()

    def configure(self, changes):
        with self.transaction() as state:
            if "selected_ids" in changes:
                ids = changes["selected_ids"]
                if (not isinstance(ids, list) or not all(isinstance(i, str) for i in ids)
                        or len(set(ids)) != len(ids) or any(self.find(state, i)["kind"] != "phase" for i in ids)):
                    raise Problem("有序物相列表无效。")
                state["selected_ids"] = ids
            params = changes.get("last_params", {})
            if not isinstance(params, dict) or set(params) - {"mode", "radiation", "instrument"}:
                raise Problem("精修参数无效。")
            if params.get("mode", "powder") not in ("powder", "layered") or params.get("radiation", "") not in RADIATION:
                raise Problem("样品模式或辐射源无效。")
            if params.get("instrument") and self.find(state, params["instrument"])["kind"] != "instrument":
                raise Problem("仪器文件类型无效。")
            state["last_params"].update(params)
            if "quick_radiation" in changes:
                values = changes["quick_radiation"]
                if (not isinstance(values, dict) or values.get("source") not in ("cu", "co", "mo", "custom")
                        or not all(isinstance(values.get(k), (int, float)) and 0 < values[k] <= 10
                                   for k in ("wave", "wave2"))):
                    raise Problem("快速分析波长无效。")
                state["preferences"]["quick_radiation"] = {k: values[k] for k in ("source", "wave", "wave2")}

    def remember(self, identifier, *, remove=False):
        with self.transaction() as state:
            recent = [key for key in state["recent"] if key != identifier]
            state["recent"] = recent if remove else [identifier, *recent][:20]
