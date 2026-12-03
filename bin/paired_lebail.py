"""Frozen terminal project, native CW profiles and weighted proportional intensity extraction."""
from shutil import copyfile
import numpy as np
from scipy.sparse import coo_matrix
from GSASII import GSASIIpwd as pwd, GSASIIscriptable as G

WARNING = "LeBail标尺异常（需复核重叠峰提取）"


def observed(h):
    x,y,w,yc,b = (np.asarray(h.getdata(key),float) for key in
                  ("x","yobs","yweight","ycalc","background"))
    lo,hi=h.data["Limits"][1]
    use=(x>=lo)&(x<=hi)&(w>0)&~np.ma.getmaskarray(h.getdata("x"))
    for left,right in h.data["Limits"][2:]:
        use &= (x<left)|(x>right)
    return x,y,np.where(use,w,0.),yc,b


def kernel(g):
    h=g.histogram(0)
    x,y,w,yc,b=observed(h)
    ip=h.InstrumentParameters
    shl=max(.002,ip["SH/L"][1])
    delta=360/np.pi*(ip["Lam2"][1]-ip["Lam1"][1])/ip["Lam1"][1] if "Lam2" in ip else 0.
    rows,cols,data,seed=[],[],[],[]
    for p in g.phases():
        refs=h.reflections()[p.name]["RefList"]
        for r in refs:
            j=len(seed)
            seed.append(r[9])
            lines=[(r[5],1.)]
            if delta:
                lines.append((r[5]+delta*np.tan(np.deg2rad(r[5]/2)),ip["I(L2)/I(L1)"][1]))
            for pos,ratio in lines:
                _,left,right=pwd.getWidthsCW(pos,r[6],r[7],shl)
                low,high=np.searchsorted(x,[pos-left,pos+right])
                if high<=low:
                    continue
                fp=pwd.getFCJVoigt3(pos,r[6],r[7],shl,x[low:high])[0]
                rows.append(np.arange(low,high))
                cols.append(np.full(high-low,j))
                data.append(fp*(ratio*r[11]))
    A=coo_matrix((np.concatenate(data),(np.concatenate(rows),np.concatenate(cols))),
                 shape=(len(x),len(seed))).tocsr()
    return A,np.array(seed),y,w,yc,b


def rwp(y,calc,w):
    return float(100*np.sqrt(np.dot(w,(y-calc)**2)/np.dot(w,y**2)))


def intensity_statistics(A,y,w,calc):
    """Effective rank of the weighted intensity design. Coincident columns count once."""
    from scipy.sparse.csgraph import connected_components
    weighted=A.multiply(np.sqrt(w)[:,None]).tocsc()
    norm=np.sqrt(np.asarray(weighted.power(2).sum(axis=0))).ravel()
    active=norm>0
    Z=weighted[:,active].multiply(1/norm[active]).tocsr()
    gram=(Z.T@Z).tocsr()
    count,labels=connected_components(gram,directed=False)
    rank=0
    for i in range(count):
        ids=np.flatnonzero(labels==i)
        ev=np.linalg.eigvalsh(gram[ids][:,ids].toarray())
        rank+=int((ev>max(ev[-1],1.)*1e-10).sum())
    n=int(np.count_nonzero(w))
    gof=float(np.sqrt(np.dot(w,(y-calc)**2)/(n-rank))) if n>rank else None
    return dict(k=rank,rank=rank,intensity_columns=int(active.sum()),gof=gof,
                rexp=rwp(y,calc,w)/gof if gof else None)


def extract(A,u,y,w,b):
    """Weighted proportional partition of overlapping profiles; only nonnegative F² move."""
    # Split the net counts to keep the multiplicative update positive for negative net observations.
    net=y-b
    numerator=A.T@(w*np.maximum(net,0))
    negative=A.T@(w*np.maximum(-net,0))
    u=np.maximum(u,1e-10*max(1.,np.median(u)))
    trace=[rwp(y,b+A@u,w)]
    for block in range(1,251):
        for _ in range(10):
            denominator=A.T@(w*(A@u))+negative
            u*=np.divide(numerator,denominator,out=np.ones_like(u),where=denominator>0)
        trace.append(rwp(y,b+A@u,w))
        if trace[-1]>trace[-2]+1e-7:
            raise ValueError("加权提取残差上升")
        if block>=3 and max(abs(np.diff(trace[-3:])))<.0005:
            return u,trace
    raise ValueError("强度提取未达到连续两轮收敛标准")


def freeze(g):
    h=g.histogram(0)
    for item in h.InstrumentParameters.values():
        if len(item)==3:
            item[2]=False
    for item in h.data["Sample Parameters"].values():
        if isinstance(item,list) and len(item)==2 and isinstance(item[1],bool):
            item[1]=False
    h.data["Background"][0][1]=False
    for p in g.phases():
        p.set_refinements({"Cell":False,"LeBail":True})
        for atom in p.data["Atoms"]:
            atom[2]=" "
        hp=p.data["Histograms"][h.name]
        hp["Scale"][1]=False
        hp["Pref.Ori."][2]=False
        for key in ("Size","Mustrain"):
            for idx in (2,5):
                hp[key][idx]=[False]*len(hp[key][idx])
        hp["HStrain"][1]=[False]*len(hp["HStrain"][1])
    for key in ("Phase","HAP","Hist","Global"):
        g.data["Constraints"]["data"][key]=[]
    g.data["Controls"]["data"]["newLeBail"]=False


def assign(g,u):
    offset=0
    for p in g.phases():
        rr=g.histogram(0).reflections()[p.name]["RefList"]
        rr[:,8:10]=u[offset:offset+len(rr),None]
        offset+=len(rr)
    if offset!=len(u):
        raise ValueError("原生 HKL 列表发生变化")


def weighted_pair(source,path):
    copyfile(source,path)
    g=G.G2Project(str(path))
    A,seed,y,w,yc,b=kernel(g)
    use=w>0
    np.testing.assert_allclose((A@seed+b)[use],yc[use],rtol=5e-6,atol=.001,
                               err_msg="终版结构强度未重构出原生逐通道曲线")
    struct=rwp(y,yc,w)
    u,trace=extract(A,seed,y,w,b)
    freeze(g)
    assign(g,u)
    g.save()
    ok,detail=G.G2strMain.DoLeBail(str(path),cycles=1)
    if not ok:
        raise ValueError(str(detail))
    g=G.G2Project(str(path))
    _,y2,w2,calc,b2=observed(g.histogram(0))
    np.testing.assert_array_equal(w2,w)
    np.testing.assert_array_equal(y2,y)
    np.testing.assert_allclose(b2,b,rtol=1e-10,atol=1e-7)
    np.testing.assert_allclose(calc[use],(A@u+b)[use],rtol=5e-6,atol=.001)
    final=rwp(y,calc,w)
    # DoLeBail stores the subsequent unweighted update after calculating this curve.
    # Store the F² actually used for the verified native profile.
    assign(g,u)
    g.save()
    return dict(**intensity_statistics(A,y,w,calc),rwp=final,rp=float(100*np.sum(abs(y[use]-calc[use]))/np.sum(abs(y[use]))),
                N=int(use.sum()),structural_rwp=struct,iterations=10*(len(trace)-1),rwp_history=trace,
                native_forward_difference_pp=final-trace[-1],delta_last_pp=trace[-1]-trace[-2],
                warning=WARNING if final>struct+.1 else None,
                method="终版冻结；按原始权重比例分配重叠强度，GSAS-II 原生 FCJ 正算复核")


def paired(source,path):
    try:
        return weighted_pair(source,path)
    except (ValueError,RuntimeError,ArithmeticError,AssertionError,np.linalg.LinAlgError) as exc:
        # Keep the structural delivery usable if a particular profile cannot be reconstructed.
        # The native comparator is explicitly flagged even if it happens to have a low Rwp.
        path.replace(path.with_name(path.stem+"_weighted_attempt.gpx"))
        copyfile(source,path)
        g=G.G2Project(str(path))
        _,y,w,yc,b=observed(g.histogram(0))
        structural=rwp(y,yc,w)
        freeze(g)
        g.save()
        history=[]
        for block in range(1,41):
            ok,detail=G.G2strMain.DoLeBail(str(path),cycles=10)
            if not ok:
                raise ValueError(f"终版原生强度提取失败：{detail}；加权提取：{exc}") from exc
            g=G.G2Project(str(path))
            _,_,_,yc,_=observed(g.histogram(0))
            history.append(rwp(y,yc,w))
            if len(history)>=3 and max(abs(np.diff(history[-3:])))<.01:
                break
        u=np.concatenate([g.histogram(0).reflections()[p.name]["RefList"][:,9].copy() for p in g.phases()])
        ok,info=G.G2strMain.DoLeBail(str(path),cycles=1)
        if not ok:
            raise ValueError(str(info))
        g=G.G2Project(str(path))
        _,_,_,yc,_=observed(g.histogram(0))
        assign(g,u)
        g.save()
        use=w>0
        final=rwp(y,yc,w)
        return dict(rwp=final,rp=float(100*np.sum(abs(y[use]-yc[use]))/np.sum(abs(y[use]))),
                    N=int(use.sum()),structural_rwp=structural,iterations=10*block+1,rwp_history=history+[final],
                    delta_last_pp=final-history[-1],warning=WARNING,diagnostic=str(exc),
                    converged=len(history)>=3 and max(abs(np.diff(history[-3:])))<.01 and abs(final-history[-1])<.01,
                    method="终版冻结；加权核核验失败，附带原生迭代对照供人工复核")
