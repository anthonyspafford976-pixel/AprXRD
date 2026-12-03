"""Propagate the final independent covariance through GSAS-II ties and chemical-phase sums."""
import numpy as np
from GSASII import GSASIIlattice as lat, GSASIImapvars as mv, GSASIIstrIO as io


def physical_results(g,initial,dual):
    cv=g.data["Covariance"]["data"]
    names=list(cv["varyList"])
    cov=np.asarray(cv["covMatrix"])
    err,_=io.ReadCheckConstraints(str(g.filename))
    if err:
        raise ValueError(err)
    deps=set(mv.GetDependentVars())
    def derivative(key):
        vec=np.zeros(len(names))
        if key in names:
            vec[names.index(key)]=1.
        elif key in deps:
            for v,factor in zip(*mv.getInvConstraintEq(key,names)):
                if v in names:
                    vec[names.index(v)]+=float(factor)
        return vec
    def sigma(J):
        return np.sqrt(np.maximum(np.einsum("ik,kl,il->i",J,cov,J),0.))
    h=g.histogram(0)
    amounts={}
    gradients={}
    result={}
    for p in g.phases():
        gen=p.data["General"]
        name=g.phase(0).name if dual and p.name==g.phase(0).name+"_random" else p.name
        mass=gen["Mass"]
        amounts[name]=amounts.get(name,0.)+mass*p.data["Histograms"][h.name]["Scale"][0]
        gradients[name]=gradients.get(name,0)+mass*derivative(f"{p.id}:{h.id}:Scale")
        if name in result:
            continue
        prefix=f"{p.id}::"
        A=lat.cell2A(gen["Cell"][1:7])
        def cell(values):
            pars={prefix+f"A{i}":v for i,v in enumerate(values)}
            full=io.cellFill(prefix,gen["SGData"],pars,{})[0]
            return np.array([*lat.A2cell(full),lat.calc_V(full)])
        final=cell(A)
        J=np.zeros((7,len(names)))
        for i,val in enumerate(A):
            jac=derivative(prefix+f"A{i}")
            if not jac.any():
                continue
            offset=np.zeros(6)
            step=max(abs(val)*1e-5,1e-9)
            offset[i]=step
            J+=np.outer((cell(A+offset)-cell(A-offset))/(2*step),jac)
        old=np.asarray(initial[name]["cell"]).copy()
        old[6]=lat.calc_V(lat.cell2A(old[:6]))
        result[name]=dict(initial=old.tolist(),final=final.tolist(),esd=sigma(J).tolist(),
                          percent=(100*(final/old-1)).tolist())
    total=sum(amounts.values())
    Jtotal=sum(gradients.values())
    for name in result:
        fraction=amounts[name]/total
        grad=(gradients[name]-fraction*Jtotal)/total
        result[name].update(wt_pct=100*fraction,wt_esd=100*float(sigma(grad[None,:])[0]))
    return result
