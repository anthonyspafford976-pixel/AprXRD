"""Loopback-only standard-library HTTP frontend for the validated GSAS-II kit."""
import argparse
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import parse_qs,quote,unquote,urlsplit
import webbrowser

UI=Path(__file__).resolve().parent
sys.path.insert(0,str(UI))
from jobs import Queue
from runtime import workstation_runtime
from apr_data import decisions,example,pattern,profile,selected_wavelength
from library import (ROOT,UserStore,CIF,PATTERNS,Problem,atomic_json,child,files,history,local_dir,
                     name_ok,read_json,result_folder)

STATIC={"/":("index.html","text/html"),"/style.css":("style.css","text/css"),
        "/app.js":("app.js","text/javascript"),"/plot.js":("plot.js","text/javascript"),
        "/icons.svg":("icons.svg","image/svg+xml"),"/aprxrd.ico":("aprxrd.ico","image/x-icon"),
        "/avatar-256.png":("avatar-256.png","image/png"),"/favicon.ico":("aprxrd.ico","image/x-icon"),
        "/Inter.ttf":("Inter.ttf","font/ttf")}
STATIC.update({"/"+name:(name,mime) for name,mime in (
    ("analysis.js","text/javascript"), ("analysis_plot.js","text/javascript"),
    ("analysis.css","text/css"), ("analysis.html","text/html"))})
RESULT_TYPES={"体检报告.html":"text/html","final_fit.png":"image/png",
              "final.gpx":"application/octet-stream","final.lst":"text/plain","final.cif":"text/plain",
              "origin_profile.csv":"text/csv","origin_hkl.csv":"text/csv",
              "decision_trace.csv":"text/csv","decision_log.json":"application/octet-stream",
              "RISK_AND_CAVEATS.md":"text/markdown"}
DATA_VIEWS={"/api/profile":profile,"/api/decisions":decisions}
MAX_UPLOAD=256*1024*1024


class HTTP(ThreadingHTTPServer):
    daemon_threads=True
    allow_reuse_address=False

    def server_bind(self):
        if os.name=="nt":
            self.socket.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
        super().server_bind()


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(60)

    def log_message(self,*args):
        pass

    def send(self,code,value,mime="application/json",extra=None):
        try:
            self.send_payload(code,value,mime,extra)
        except (ConnectionError,TimeoutError):
            # Reloading or leaving a temporary session cancels outstanding requests.
            self.close_connection=True

    def send_payload(self,code,value,mime,extra):
        if mime=="application/json":
            value=json.dumps(value,ensure_ascii=False,allow_nan=False).encode("utf8")
        isfile=isinstance(value,Path)
        self.send_response(code)
        self.send_header("Content-Type",mime+("; charset=utf-8" if mime.startswith("text/") or mime=="application/json" else ""))
        self.send_header("Content-Length",str(value.stat().st_size if isfile else len(value)))
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Referrer-Policy","no-referrer")
        report=mime=="text/html" and self.path.startswith("/results/")
        csp=("default-src 'none'; style-src 'unsafe-inline'; img-src data:; sandbox; frame-ancestors 'self'" if report
             else "default-src 'self'; connect-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'self'")
        self.send_header("Content-Security-Policy",csp)
        for k,v in (extra or {}).items():
            self.send_header(k,v)
        self.end_headers()
        if isfile:
            with value.open("rb") as f:
                shutil.copyfileobj(f,self.wfile)
        else:
            self.wfile.write(value)

    def check(self,mutating):
        host=f"127.0.0.1:{self.server.server_port}"
        origin=self.headers.get("Origin")
        if self.headers.get("Host")!=host or (origin and origin!="http://"+host):
            raise Problem("仅接受本地工作台请求。",403)
        if mutating and not secrets.compare_digest(self.headers.get("X-Studio-Token",""),self.server.token):
            raise Problem("会话已更新，请刷新页面。",403)

    def get(self,path):
        if path in STATIC:
            filename,mime=STATIC[path]
            if path=="/favicon.ico" and not (UI/filename).is_file():
                filename,mime=STATIC["/avatar-256.png"]
            if not (UI/filename).is_file():
                raise Problem("资源不存在。",404)
            return self.send(200,UI/filename,mime)
        if path in DATA_VIEWS or path in ("/api/pattern","/api/wavelength"):
            params=parse_qs(urlsplit(self.path).query,keep_blank_values=True)
            if any(len(values)!=1 for values in params.values()):
                raise Problem("查询参数重复。")
            instrument=params.get("instrument",[""])[0]
            radiation=params.get("radiation",[""])[0]
            if not self.server.runtime["available"] and path in ("/api/pattern","/api/wavelength"):
                wave = {"angstrom":None,"line":None,"source":"精修仪器参数需要 GSAS-II 环境"}
                if path=="/api/wavelength":
                    return self.send(200,wave)
                from analysis_api import execute
                from apr_data import chart_data
                data = execute("pattern",{"id":params.get("id",[""])[0]})
                chart = chart_data(data["name"],{"x":data["x"],"observed":data["y"]})
                return self.send(200,{**chart,"wavelength":wave})
            if path=="/api/wavelength":
                return self.send(200,selected_wavelength(instrument,radiation))
            identifier=params.get("id",[""])[0]
            if not identifier:
                raise Problem("需要指定一份谱图或结果。")
            if path=="/api/pattern":
                return self.send(200,pattern(identifier,instrument,radiation))
            return self.send(200,DATA_VIEWS[path](identifier))
        if path=="/api/state":
            with self.server.jobs.lock:
                settings = UserStore().snapshot()
                library = settings.pop("library")
                data=dict(patterns=files("input_data", PATTERNS), settings=settings,
                          phases=[r for r in library if r["kind"] == "phase"],
                          instruments=[r for r in library if r["kind"] == "instrument"],
                          token=self.server.token, environment=self.server.runtime, history=history())
            return self.send(200,data)
        if path=="/api/status":
            return self.send(200,self.server.jobs.status())
        if path.startswith("/results/"):
            parts=path.split("/")
            if len(parts)!=4 or parts[3] not in RESULT_TYPES:
                raise Problem("结果文件不存在。",404)
            folder=result_folder(parts[2])
            file=child(folder,parts[3],{Path(parts[3]).suffix})
            if file.suffix in (".png",".html"):
                return self.send(200,file,RESULT_TYPES[file.name])
            if file.suffix==".gpx":
                if not read_json(folder/"summary.json").get("native",{}).get("passed"):
                    raise Problem("该工程尚未通过交付复算。",409)
            return self.send(200,file,RESULT_TYPES[file.name],{"Content-Disposition":f'attachment; filename="{file.name}"'})
        raise Problem("页面不存在。",404)

    def length(self,maximum):
        try:
            n=int(self.headers["Content-Length"])
        except (TypeError,ValueError):
            raise Problem("需要明确的文件长度。",411)
        if not 0<n<=maximum:
            raise Problem("文件为空或超出大小限制。",413)
        return n

    def upload(self):
        name=name_ok(unquote(self.headers.get("X-Filename",""),errors="strict"))
        suffix = Path(name).suffix.lower()
        if suffix not in PATTERNS | CIF | {".instprm"}:
            raise Problem("请选择谱图、CIF 或 .instprm 文件。")
        n=self.length(MAX_UPLOAD)
        folder=local_dir("input_data")
        tmp=None
        try:
            with tempfile.NamedTemporaryFile(dir=folder,suffix=".upload",delete=False) as f:
                tmp=Path(f.name)
                left=n
                while left:
                    block=self.rfile.read(min(left,256*1024))
                    if not block:
                        raise Problem("上传提前结束。")
                    f.write(block)
                    left-=len(block)
            with self.server.jobs.lock:
                identifier = self.headers.get("X-Relocate-Id")
                store = UserStore()
                if suffix in CIF | {".instprm"}:
                    saved = store.import_file(tmp, name, identifier)
                    return self.send(201, saved)
                if identifier:
                    identifier = unquote(identifier, errors="strict")
                    prefix, _, old = identifier.rpartition("/")
                    if prefix != "input_data" or identifier not in store.snapshot()["recent"]:
                        raise Problem("请选择最近谱图中的失联记录。")
                    if Path(name_ok(old)).suffix.lower() != suffix or (folder/old).exists() or (folder/old).is_symlink():
                        raise Problem("请为失联谱图选择相同格式的文件。")
                    name = old
                target=folder/name
                count=1
                while target.exists() or target.is_symlink():
                    count+=1
                    target=folder/(Path(name).stem+f" ({count})"+Path(name).suffix)
                tmp.rename(target)
                try:
                    store.remember(target.relative_to(ROOT).as_posix())
                except Exception:
                    target.unlink()
                    raise
            return self.send(201,dict(id=target.relative_to(ROOT).as_posix(),name=target.name,size=n))
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)

    def post(self,path):
        if path=="/api/upload":
            return self.upload()
        analysis = path.startswith("/api/analysis/")
        body=json.loads(self.rfile.read(self.length(16*1024*1024 if analysis else 65536)))
        if not isinstance(body,dict):
            raise Problem("请求须为 JSON 对象。")
        jobs=self.server.jobs
        if analysis:
            from analysis_api import execute
            action=path.removeprefix("/api/analysis/")
            if action=="export":
                from peak_analysis.export import export_table
                kind=body.get("format")
                mime={"csv":"text/csv","xlsx":"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}
                if kind not in mime:
                    raise Problem("请选择 Excel 或 CSV。")
                return self.send(200,export_table(body),mime[kind],{"Content-Disposition":f'attachment; filename="AprXRD-analysis.{kind}"'})
            return self.send(200,execute(action,body))
        if path=="/api/example":
            with jobs.lock:
                data=example()
            return self.send(200,data)
        if path=="/api/run":
            if not self.server.runtime["available"]:
                raise Problem("精修需要 GSAS-II。请完成环境自检后重新打开工作站。",409)
            return self.send(202,jobs.submit(body))
        if path == "/api/settings":
            UserStore().configure(body)
        elif path == "/api/recent":
            key = body.get("id", "")
            if not isinstance(key, str):
                raise Problem("谱图路径无效。")
            folder, _, name = key.rpartition("/")
            if folder != "input_data":
                raise Problem("请选择已导入的谱图。")
            child(local_dir(folder), name, PATTERNS)
            UserStore().remember(key)
        elif path in ("/api/library/rename", "/api/library/delete"):
            with jobs.lock:
                key = body.get("id")
                if path.endswith("/rename"):
                    UserStore().rename(key, body.get("name"))
                else:
                    if jobs.uses(key):
                        raise Problem("该文件正在队列中使用。",409)
                    UserStore().remove(key)
        elif path=="/api/cancel":
            jobs.cancel(body.get("id"))
        elif path=="/api/delete":
            with jobs.lock:
                p=child(local_dir("input_data"),body.get("name"),PATTERNS)
                if jobs.uses(p.relative_to(ROOT).as_posix()):
                    raise Problem("该文件正在队列中使用。",409)
                p.unlink()
                UserStore().remember(p.relative_to(ROOT).as_posix(), remove=True)
        elif path=="/api/open_folder":
            folder=result_folder(body.get("id"))
            if os.name!="nt":
                raise Problem("打开资源管理器需要 Windows。",400)
            subprocess.Popen([str(Path(os.environ["SystemRoot"])/"explorer.exe"),str(folder)])
        elif path=="/api/shutdown":
            with jobs.lock:
                jobs.closing=True
            self.send(200,{"ok":True})
            threading.Thread(target=self.server.shutdown,daemon=True).start()
            return
        else:
            raise Problem("接口不存在。",404)
        self.send(200,{"ok":True})

    def dispatch(self,mutating):
        try:
            self.check(mutating)
            path=unquote(urlsplit(self.path).path,errors="strict")
            (self.post if mutating else self.get)(path)
        except Problem as e:
            self.send(e.code,{"error":str(e)})
        except (ConnectionError,TimeoutError):
            return
        except (UnicodeError,ValueError,TypeError) as e:
            self.send(400,{"error":"格式错误："+str(e)})
        except OSError as e:
            self.send(500,{"error":"本机文件操作失败："+str(e)})

    def do_GET(self):
        self.dispatch(False)

    def do_POST(self):
        self.dispatch(True)


@contextmanager
def instance():
    import msvcrt
    folder=ROOT/".studio"
    folder.mkdir(exist_ok=True)
    local_dir(".studio")
    with (folder/"service.lock").open("a+b") as f:
        f.seek(0)
        try:
            msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:
            yield False
            return
        try:
            yield True
        finally:
            f.seek(0)
            msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-browser",action="store_true")
    parser.add_argument("--port",type=int,default=8765)
    args=parser.parse_args()
    if not 0<=args.port<=65535:
        parser.error("无效端口")
    for d in ("input_data","results"):
        (ROOT/d).mkdir(exist_ok=True)
    with instance() as owned:
        marker=ROOT/".studio/service.json"
        if not owned:
            for _ in range(30):
                try:
                    port=int(read_json(marker)["port"])
                    if not 0<port<=65535:
                        raise ValueError
                    url=f"http://127.0.0.1:{port}/"
                    if not args.no_browser:
                        webbrowser.open(url)
                    print(url,flush=True)
                    return
                except (OSError,KeyError,ValueError):
                    time.sleep(.1)
            raise SystemExit("已有工作台正在启动，请稍后再次打开。")
        marker.unlink(missing_ok=True)
        for port in ([0] if args.port==0 else [*range(args.port,min(args.port+100,65536)),0]):
            try:
                service=HTTP(("127.0.0.1",port),Handler)
                break
            except OSError as exc:
                if not port:
                    raise exc
        with service:
            service.token=secrets.token_hex(32)
            service.runtime=workstation_runtime()
            service.jobs=Queue()
            url=f"http://127.0.0.1:{service.server_port}/"
            try:
                atomic_json(marker,{"port":service.server_port,"pid":os.getpid()})
                print("AprXRD  "+url,flush=True)
                if not args.no_browser:
                    webbrowser.open(url)
                service.serve_forever(poll_interval=.15)
            except KeyboardInterrupt:
                pass
            finally:
                service.jobs.stop()
                marker.unlink(missing_ok=True)


if __name__=="__main__":
    main()
