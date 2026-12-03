"""Persist candidate endpoints independently of the checkpoint retained for the next trial."""
import csv
import json
import math
import re
import numpy as np


class GateError(ValueError):
    def __init__(self, parameter, value, threshold, reason):
        super().__init__(reason)
        self.parameter,self.value,self.threshold=parameter,value,threshold


def endpoint(project,path):
    """A fresh listing distinguishes an attempted solve from covariance inherited on cloning."""
    listing=path.with_suffix(".lst")
    text=listing.read_text(errors="replace") if listing.exists() else ""
    matches=re.findall(r"wR\s*=\s*([\d.]+)%,\s*chi\*\*2\s*=\s*\S+,\s*GOF\s*=\s*([\d.]+)",text)
    if not matches:
        log=path.with_suffix(".log")
        if log.exists():
            lines=log.read_text(encoding="utf8",errors="replace")
            cycles=re.findall(r"Cycle\s+\d+:[^\n]*?Chi\*\*2:\s*([\d.eE+\-]+) for (\d+) obs\.[^\n]*?SVD=(\d+)",lines)
            params=re.findall(r"refinement on (\d+) variables",lines)
            if cycles and params:
                from paired_lebail import observed
                _,y,w,_,_=observed(project(str(path)).histogram(0))
                chi,n,svd=cycles[-1]
                k=int(params[-1])
                if int(n)>k and np.dot(w,y*y)>0 and int(n)==np.count_nonzero(w):
                    return dict(rwp=100*float(np.sqrt(float(chi)/np.dot(w,y*y))),
                                gof=float(np.sqrt(float(chi)/(int(n)-k))),rank=k-int(svd),k=k,
                                precision="last solver cycle, rounded chi-square")
        return {}
    rwp,gof=map(float,matches[-1])
    hist=re.findall(r"Final refinement wR\s*=\s*([\d.]+)%",text)
    rwp=float(hist[-1]) if hist else rwp
    result=dict(rwp=rwp,gof=gof,precision="native listing")
    try:
        g=project(str(path))
        c=g.data["Covariance"]["data"]
        h=g.histogram(0)
        if abs(h.residuals["wR"]-rwp)<.0051 and abs(c["Rvals"]["GOF"]-gof)<.0051:
            k=len(c["varyList"])
            s=np.asarray(c["sig"])
            rank=int(np.linalg.matrix_rank(c["covMatrix"]/np.outer(s,s))) if k and np.all(s>0) else None
            try:
                from paired_lebail import observed
            except ModuleNotFoundError:
                from xrd_practical.paired_lebail import observed
            _,y,w,yc,_=observed(h)
            ss=float(np.dot(w,(y-yc)**2))
            n=int(np.count_nonzero(w))
            result.update(rwp=float(h.residuals["wR"]),gof=float(c["Rvals"]["GOF"]),
                          rank=rank,k=k,svd0=c["Rvals"].get("SVD0"),precision="native project")
            if n>k:
                result.update(gof=float(np.sqrt(ss/(n-k))),rwp=float(100*np.sqrt(ss/np.dot(w,y*y))))
    except (KeyError,ValueError,TypeError,ArithmeticError,np.linalg.LinAlgError):
        pass
    return result


class Decisions:
    def __init__(self,dest):
        self.dest=dest
        self.rows=[]

    def add(self,stage,name,status,met,reason,param=None,value=None,threshold=None,**extra):
        m=met or {}
        row=dict(step_id=len(self.rows)+1,stage=stage,candidate_name=name,status=status,
                 Rwp=m.get("rwp"),GOF=m.get("gof"),
                 rank_vs_vars=f"{m.get('rank','?')}/{m['k']}" if "k" in m else None,
                 trigger_param=param,measured_value=value,threshold=threshold,reason_cn=str(reason))
        row.update(extra)
        self.rows.append(row)
        self.flush()
        return row

    def change(self,name,status,reason,param,value,threshold):
        row=next(r for r in reversed(self.rows) if r["candidate_name"]==name)
        row.update(status=status,reason_cn=reason,trigger_param=param,measured_value=value,threshold=threshold)
        self.flush()

    def flush(self):
        def clean(x):
            if isinstance(x,dict):
                return {k:clean(v) for k,v in x.items()}
            if isinstance(x,(tuple,list)):
                return [clean(v) for v in x]
            if isinstance(x,float) and not math.isfinite(x):
                return str(x)
            return x
        rows=clean(self.rows)
        target=self.dest/"decision_log.json"
        target.write_text(json.dumps(rows,ensure_ascii=False,indent=2,allow_nan=False,default=str),encoding="utf8")
        with (self.dest/"decision_trace.csv").open("w",encoding="utf-8-sig",newline="") as f:
            writer=csv.DictWriter(f,fieldnames=list(dict.fromkeys(k for row in rows for k in row)))
            writer.writeheader()
            for row in rows:
                writer.writerow({k:json.dumps(v,ensure_ascii=False,default=str) if isinstance(v,(list,dict)) else v for k,v in row.items()})


def failure_gate(exc,m):
    if isinstance(exc,GateError):
        return exc.parameter,exc.value,exc.threshold
    if hasattr(exc,"parameter"):
        return exc.parameter,exc.value,exc.threshold
    kind=getattr(exc,"kind","solver")
    if kind=="rank":
        return "rank / SVD0",str(exc),"rank=k，SVD0=0"
    if "bound" in kind:
        return "活动参数",str(exc),"严格位于上下界内"
    if kind=="convergence":
        return "converged",False,True
    return "物理/数值审查",str(exc),"全部通过"
