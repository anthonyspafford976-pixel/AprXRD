"""One serialized queue per kit. The v1.1 entry point owns all scientific computation."""
from collections import deque
import hashlib
import json
from pathlib import Path
import shutil
import threading
import time
import uuid
from library import ROOT, Problem, atomic_json, child, job_spec, local_dir, result, trace_tail
from processes import Worker


class Queue:
    def __init__(self):
        self.lock=threading.Condition(threading.RLock())
        self.waiting=deque()
        self.current=None
        self.latest=None
        self.process=None
        self.closing=False
        self.thread=threading.Thread(target=self.loop,name="refinement-queue")
        self.thread.start()

    def submit(self,body):
        with self.lock:
            if self.closing:
                raise Problem("服务正在关闭。",409)
            spec=job_spec(body)
            signature=hashlib.sha256(json.dumps(spec,sort_keys=True).encode()).hexdigest()
            for item in [self.current,*self.waiting]:
                if item and item["signature"]==signature:
                    return {"id":item["id"],"duplicate":True}
            item=dict(id=uuid.uuid4().hex,spec=spec,signature=signature,cancel=False,dirs=[],index=0,
                      start=None,logs=deque(maxlen=40),state="queued",message="")
            self.waiting.append(item)
            self.lock.notify()
            return {"id":item["id"],"duplicate":False}

    def uses(self,identifier):
        return any(item and identifier in (item["spec"]["patterns"]+item["spec"]["phases"]+[item["spec"]["instrument"]])
                   for item in [self.current,*self.waiting])

    def cancel(self,id_):
        with self.lock:
            if self.current and self.current["id"]==id_:
                self.current["cancel"]=True
                if self.process:
                    self.process.stop()
            else:
                for item in self.waiting:
                    if item["id"]==id_:
                        self.waiting.remove(item)
                        return
                raise Problem("该任务已结束。",409)

    def stop(self):
        with self.lock:
            self.closing=True
            self.waiting.clear()
            if self.current:
                self.cancel(self.current["id"])
            self.lock.notify_all()
        self.thread.join()

    def loop(self):
        while True:
            with self.lock:
                self.lock.wait_for(lambda:self.closing or self.waiting)
                if self.closing:
                    return
                item=self.waiting.popleft()
                self.current=item
                item.update(start=time.monotonic(),state="running")
            try:
                self.execute(item)
            except Exception as exc:
                with self.lock:
                    item.update(state="failed",message=str(exc))
            finally:
                with self.lock:
                    if item["cancel"]:
                        item.update(state="cancelled",message="任务已中止，已完成的样品结果可在历史记录中查看。")
                    if self.process:
                        self.process.close()
                    self.process=None
                    item["elapsed"]=time.monotonic()-item["start"]
                    self.latest=item
                    self.current=None

    def execute(self,item):
        spec=dict(item["spec"])
        work=local_dir(".studio")/item["id"]
        work.mkdir()
        patterns=[]
        for key in spec["patterns"]:
            p=child(local_dir("input_data"),Path(key).name)
            if p.suffix.lower()==".dat":
                # CLI's text importer accepts .xy; preserve every original byte and the source file.
                alias=work/"data"/(p.stem+".xy")
                alias.parent.mkdir(exist_ok=True)
                shutil.copyfile(p,alias)
                patterns.append(alias.relative_to(ROOT).as_posix())
            else:
                patterns.append(key)
        job={"jobs":[dict(spec,patterns=patterns)]}
        atomic_json(work/"job_config.json",job)
        with self.lock:
            if item["cancel"]:
                return
            atomic_json(ROOT/"job_config.json",job)
            self.process=worker=Worker(work/"job_config.json",ROOT)
        for raw in worker.proc.stdout:
            line=raw.decode("utf8","replace").rstrip()
            with self.lock:
                item["logs"].append(line)
                idx=item["index"]
                if idx<len(patterns):
                    prefix="正在精修 "+patterns[idx]+" → "
                    if line.startswith(prefix):
                        name=line[len(prefix):]
                        folder=child(local_dir("results"),name)
                        if folder.is_dir():
                            item["dirs"].append(name)
                            item["index"]+=1
                            original=spec["patterns"][idx]
                            atomic_json(folder/"studio_input.json",{
                                "original":original, "engine_input":patterns[idx],
                                "mode":spec["mode"], "phase_count":len(spec["phases"]),
                            })
        rc=worker.proc.wait()
        with self.lock:
            item.update(state="completed" if rc==0 else "failed",
                        message="" if rc==0 else "部分样品未完成精修，请查看日志与样品报告。")

    def status(self):
        with self.lock:
            item=self.current or (self.waiting[0] if self.waiting else self.latest)
            queued=[{"id":t["id"],"samples":[Path(p).name for p in t["spec"]["patterns"]]} for t in self.waiting]
            if not item:
                return {"state":"queued" if queued else "idle","queued":queued,"results":[],"progress_pct":0}
            folders=list(item["dirs"])
            state="stopping" if item["cancel"] and item is self.current else item["state"]
            labels=[Path(p).name for p in item["spec"]["patterns"]]
            data=dict(id=item["id"],state=state,queued=queued,index=item["index"],total=len(labels),
                      sample=labels[max(0,item["index"]-1)],elapsed=item.get("elapsed",time.monotonic()-item["start"] if item["start"] else 0),
                      message=item["message"],pid=self.process.proc.pid if self.process else None)
            logs="\n".join(item["logs"])
        stage=0
        if folders:
            work=child(local_dir("results"),folders[-1])
            if (work/"native.json").is_file() or (work/"final.gpx").is_file():
                stage=3
            elif (work/"texture").is_dir() or (work/"work/md_native.gpx").exists():
                stage=2
            elif (work/"work/struct_start.gpx").is_file():
                stage=1
            logs+="\n"+trace_tail(work/"run.log")
            branch_logs=list((work/"work").glob("*.log"))+list((work/"texture").glob("*.log"))
            if branch_logs:
                recent=max(branch_logs,key=lambda p:p.stat().st_mtime_ns)
                logs+="\n["+recent.stem+"]\n"+trace_tail(recent,1800)
        results=[]
        for folder in folders:
            try:
                results.append(result(folder))
            except (Problem,OSError,ValueError):
                pass
        progress = 100 if state == "completed" else (15,48,78,92)[stage]
        if state == "queued":
            progress = 0
        return dict(data,stage=stage,progress_pct=progress,logs=logs.strip()[-8500:],results=results)
