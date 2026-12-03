"""Whole-pattern CW Bragg–Brentano refinement from independently imported counts and CIFs."""
import csv
from contextlib import redirect_stdout,redirect_stderr
from hashlib import sha256
import json
from pathlib import Path
from shutil import copyfile
import time
import numpy as np
from scipy.ndimage import percentile_filter
from scipy.signal import find_peaks
from GSASII.GSASIIpwd import getFWHM
from GSASII import GSASIIscriptable as G
from GSASII import GSASIIlattice as lat
from powder import geometry, instrument, load_hist
from xrd_microabsorption import absorption_preflight
from xrd_texture_recovery import hap, native_metrics, recover_texture, TrialFailure
from report import publish
from decisions import Decisions, endpoint, failure_gate, GateError
from paired_lebail import paired, kernel, intensity_statistics, observed

P = G.G2Project
GRID = (.08, .12, .18, .25, .35, .5, .7, .85, 1., 1.2, 1.5, 2., 2.5, 3.)
RULES = {"G1": "Import declared local inputs; preserve full-pattern channels and weights.",
         "G2": "Estimate background and positive scales.",
         "G3": "Tier 0 and geometry: Zero=0; release specimen displacement within bounds.",
         "G5": "Compare physical breadth models; reject degenerate or clipped widths.",
         "G6": "Fix coordinates and occupations; compare shared bounded isotropic U.",
         "G7": "Start texture branches from the no-PO checkpoint.",
         "G8": "Use HAP orientation and complementary effective weights.",
         "G10": "Reject singular, frozen or boundary-limited candidates.",
         "G12": "Reopen byte-identical copy and repeat native refinement.",
         "D9": "Rollback a model which worsens the full-pattern residual."}


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def save(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf8")


def bounds(g, var, lo, hi):
    g.set_Controls("parmMin", lo, var)
    g.set_Controls("parmMax", hi, var)


def profile(g):
    h = g.histogram(0)
    _,y,w,yc,_=observed(h)
    use=w>0
    ss = np.sum(w[use]*(y[use]-yc[use])**2)
    rwp = 100*np.sqrt(ss/np.sum(w[use]*y[use]**2))
    rp = 100*np.sum(abs(y[use]-yc[use]))/np.sum(abs(y[use]))
    return dict(N=int(use.sum()), rwp=float(rwp), rp=float(rp))


def check(g, initial, structural=True):
    h = g.histogram(0)
    sp = h.data["Sample Parameters"]
    if (h.InstrumentParameters["Zero"][1:3] != [0., False] or sp["SurfRoughA"] != [1., False]
        or sp["SurfRoughB"] != [0., False] or abs(sp["Shift"][0]) >= 500 or sp["Scale"][0] <= 0):
        raise ValueError("无效几何、直方图尺度或粗糙度")
    for p in g.phases():
        hp = hap(p, h)
        if structural and hp["LeBail"]:
            raise ValueError("结构模型仍启用 Le Bail")
        if hp["Scale"][0] <= 0 or not .079999 <= hp["Pref.Ori."][1] <= 3.000001:
            raise ValueError("物相尺度或 MD 超出物理范围")
        original = initial[p.name if p.name in initial else p.name.removesuffix("_random")]
        # Eigenvalues bound length changes of every interatomic vector with fixed fractional sites.
        transform = lat.cell2AB(p.data["General"]["Cell"][1:7])[0] @ original["inverse"]
        stretches = np.linalg.svd(transform, compute_uv=False)
        if not np.all((stretches > .90) & (stretches < 1.10)):
            raise GateError("晶格主伸长比",stretches.tolist(),[.90,1.10],"晶格应变超过 ±10%")
        for atom, site in zip(p.data["Atoms"], original["sites"], strict=True):
            if not np.allclose(atom[3:7], site, rtol=0, atol=1e-8) or not 0 <= atom[6] <= 1:
                raise ValueError("坐标或占位改变")
            if atom[9] == "I" and not .00001 <= atom[10] <= .15:
                raise GateError("Uiso",atom[10],[.00001,.15],"Uiso 超出物理范围")
        rr = np.array(h.reflections()[p.name]["RefList"])
        valid = rr[(rr[:,5] >= h.data["Limits"][1][0]) & (rr[:,5] <= h.data["Limits"][1][1])]
        if not len(valid) or not np.isfinite(valid[:,4:8]).all() or (valid[:,6:8] <= .001000001).any():
            raise GateError("min(σ², γ)",float(valid[:,6:8].min()) if len(valid) else None,
                            ">0.001000001","合成反射峰宽截底或无有效反射")


def inspect(g, initial):
    m = native_metrics(g)
    check(g, initial)
    h = g.histogram(0)
    cv = g.data["Covariance"]["data"]
    v = m["variables"]
    if not any(x.endswith(":Scale") for x in v) or not any("Back;" in x for x in v):
        raise ValueError("原生复算缺少尺度或背景活动变量")
    s = np.asarray(cv["sig"])
    c = np.asarray(cv["covMatrix"]) / np.outer(s, s)
    m.update(N=profile(g)["N"], svd0=int(cv["Rvals"].get("SVD0", 0)), frozen=[str(f) for f in g.get_Frozen()],
             converged=bool(cv["Rvals"]["converged"]), native_rwp=float(h.residuals["wR"]),
             native_rp=float(h.residuals["R"]), native_gof=float(cv["Rvals"]["GOF"]),
             correlations=sorted([(v[i], v[j], float(c[i,j])) for i in range(len(v)) for j in range(i)],
                                 key=lambda pair: -abs(pair[2]))[:5])
    return m


class Run:
    def __init__(self, dest):
        self.dest = dest
        self.work = dest / "work"
        self.work.mkdir()
        self.initial = {}
        self.trace=Decisions(dest)
        self.endpoints = []
        (dest/"reports").mkdir()
        self.log = dest/"reports"/"iteration_log.csv"
        self.fields = ["stage","rule_id","rule_kind","rolled_back","rule_text","diagnosis","parameter_classes",
                       "rwp","rp","rexp","gof","decision"]
        with self.log.open("w", encoding="utf-8-sig", newline="") as f:
            csv.writer(f).writerow(self.fields)

    def logrow(self, name, rule, classes, reason, ok=True, met=None, *, status=None, gate=None, **extra):
        status=status or ("accepted" if ok else "rollback")
        self.trace.add(classes,name,status,met,reason,*(gate or (None,None,None)),**extra)
        with self.log.open("a", encoding="utf8", newline="") as f:
            csv.writer(f).writerow([name, rule, "governance" if rule[0]=="G" else "diagnostic",
                                    not ok, RULES[rule], str(reason), classes,
                                    *((met or {}).get(n) for n in ("rwp","rp","rexp","gof")),
                                    "retain" if ok else "rollback"])

    def trial(self, base, name, rule, classes, edit, ceiling=None):
        path = self.work / (name+".gpx")
        try:
            copyfile(base, path)
            g = P(str(path))
            edit(g)
            g.save()
            for attempt in range(3):
                with path.with_suffix(".log").open("a",encoding="utf8") as log,redirect_stdout(log),redirect_stderr(log):
                    g.do_refinements()
                g = P(str(path))
                if g.data["Covariance"]["data"]["Rvals"].get("converged"):
                    break
            m = inspect(g, self.initial)
            if ceiling is not None and m["rwp"] > ceiling + .00001:
                self.logrow(name,"D9",classes,"全谱 Rwp 上升",False,m,
                            gate=("Rwp (%)",m["rwp"],ceiling+.00001))
                return None
            self.logrow(name,rule,classes,"收敛并通过参数、秩及峰宽检查",True,m,
                        status="baseline" if name.startswith(("md_grid_","width_","SH")) else "accepted",
                        gate=("rank",m["rank"],m["k"]),parent=base.stem)
            if not name.startswith("md_grid_"):
                self.endpoints.append((path,m))
            return path, m
        except Exception as exc:
            candidate=endpoint(P,path)
            self.logrow(name,rule,classes,"候选未通过："+str(exc),False,candidate,
                        gate=failure_gate(exc,candidate),parent=base.stem,
                        metric_source=candidate.get("precision","无可计算候选端点"))
            return None

    def extract(self, source, path, renew=True):
        copyfile(source, path)
        g = P(str(path))
        for p in g.phases():
            p.set_refinements({"LeBail":True})
        g.data["Controls"]["data"]["newLeBail"] = renew
        g.save()
        ok, info = G.G2strMain.DoLeBail(str(path), cycles=50)
        if not ok:
            raise ValueError(str(info))
        result=P(str(path))
        m = profile(result)
        A,_,y,w,yc,_=kernel(result)
        m.update(intensity_statistics(A,y,w,yc))
        if not np.isfinite(m["rwp"]):
            raise ValueError("Le Bail 提取生成非有限结果")
        self.logrow(path.stem,"G3","Le Bail intensities","50 次初始探针提取",met=m,status="baseline")
        return m


def scale(g):
    h, phases = g.histogram(0), g.phases()
    h.data["Sample Parameters"]["Scale"] = [1., len(phases)==1]
    for p in phases:
        hap(p,h)["Scale"] = [1., len(phases)>1]


def position(g):
    for p in g.phases():
        p.set_refinements({"Cell":True})
    g.histogram(0).set_refinements({"Sample Parameters":["Shift"]})
    bounds(g, ":0:Shift", -500., 500.)


def seed_lebail(g):
    """Estimate starting background and isotropic breadth from counts before extracting intensities."""
    h = g.histogram(0)
    x, y = [np.asarray(h.getdata(t)) for t in ("x", "yobs")]
    step = float(np.median(np.diff(x)))
    background = percentile_filter(y, 30, size=max(11, round(1.8/step)))
    coeff = np.polynomial.chebyshev.chebfit(2*(x-x[0])/(x[-1]-x[0])-1, background, 7)
    h.data["Background"][0][3:] = coeff.tolist()
    net = y-background
    ids, data = find_peaks(net, prominence=max(.05*net.max(), 5), width=1.5)
    strains = []
    for i, width_pts in zip(ids,data["widths"]):
        excess = max(0, width_pts*step-getFWHM(x[i],h.InstrumentParameters,1))
        strains.append(100*excess*np.pi/(.018*np.tan(np.deg2rad(x[i]/2))))
    seed = float(np.clip(np.median(strains),100,45000)) if strains else 100.
    for p in g.phases():
        hap(p,h)["Mustrain"][1][0] = seed
    # The Le Bail structure factor is free; choose a positive common intensity scale.
    calc = np.asarray(h.getdata("ycalc")) - np.asarray(h.getdata("background"))
    factor = np.clip(np.sum(np.maximum(net,0))/max(np.sum(np.maximum(calc,0)),1e-10),1e-7,1e5)
    h.data["Sample Parameters"]["Scale"][0] = float(factor)
    return seed


def shared_u(g):
    for p in g.phases():
        names = []
        for i, a in enumerate(p.data["Atoms"]):
            a[2], a[9], a[10] = "U", "I", .02
            names.append(f"{p.id}::AUiso:{i}")
        if len(names) > 1:
            g.add_EquivConstr(names)
        bounds(g, names[0], .008, .035)


def width(g, mode):
    p = g.phase(0)
    h = g.histogram(0)
    if mode == "W_Y":
        h.set_refinements({"Instrument Parameters":["W","Y"]})
        return
    if mode == "phase_strain":
        for ph in g.phases():
            hp = hap(ph,h)
            hp["Mustrain"][0] = "isotropic"
            hp["Mustrain"][2][:2] = [True,False]
            bounds(g,f"{ph.id}:0:Mustrain;i",.1,95000.)
        return
    key = "Size" if mode == "size" else "Mustrain"
    value = hap(p,h)[key]
    axial = mode == "axial"
    value[0] = "uniaxial" if axial else "isotropic"
    value[2][:2] = [True,axial]
    if axial:
        value[3] = [0,0,1]
    for suffix in (("i","a") if axial else ("i",)):
        bounds(g,f"{p.id}:0:{key};{suffix}", * ((.01, 2.) if key=="Size" else (.1, 95000.)))


def certify(run, source, tag):
    m = inspect(P(str(source)),run.initial)
    repeat = run.work/("native_repeat_"+tag+".gpx")
    copyfile(source,repeat)
    native = dict(passed=False,source_sha256=digest(source),copy_sha256=digest(repeat))
    try:
        if native["source_sha256"] != native["copy_sha256"]:
            raise ValueError("复算起点字节不一致")
        P(str(repeat)).do_refinements()
        again = inspect(P(str(repeat)),run.initial)
        drift = again["rwp"]-m["rwp"]
        native.update(repeat=again,delta_rwp_pp=drift)
        if abs(drift) >= .05 or again["variables"] != m["variables"]:
            raise ValueError("复算漂移或活动变量变化")
        native["passed"] = True
    except Exception as exc:
        native["reason"] = str(exc)
    run.logrow("native_repeat_"+tag,"G12","active full-pattern variables",native.get("reason","同字节副本复算通过"),
               native["passed"],native.get("repeat") or endpoint(P,repeat),
               status="baseline" if native["passed"] else "rollback",
               gate=("原生复算 |ΔRwp| (pp)",abs(native["delta_rwp_pp"]) if "delta_rwp_pp" in native else native.get("reason"),"<0.05，满秩且无触界"))
    return m,native


def refine(dest, path, cifs, inst, job, start):
    run = Run(dest)
    work = run.work
    mode = job["mode"]
    if mode not in ("powder","layered"):
        raise ValueError("mode 必须为 powder 或 layered")
    seed = work/"import.gpx"
    g = P(newgpx=str(seed))
    ipath = instrument(work,inst,job.get("radiation"))
    h = load_hist(g,path,ipath,work,job.get("bank"))
    for cif in cifs:
        p = g.add_phase(str(cif), phasename=cif.stem, histograms=[h], fmthint="CIF")
        for a in p.data["Atoms"]:
            a[2] = " "
            if a[9] == "A":
                cell = p.data["General"]["Cell"][1:7]
                ueq,invalid = lat.Uij2Ueqv(a[11:17],lat.cell2GS(cell),lat.cell2AB(cell)[0])
                if invalid or not np.isfinite(ueq):
                    raise ValueError(f"{p.name}/{a[0]} 的 CIF 热参数张量无效")
                a[9:11] = ["I", float(ueq)]
                run.logrow(p.name+"_"+a[0],"G6","Uiso",f"CIF 张量折算 Ueq={ueq:.6g} Å²")
            if a[9] == "I" and a[10] <= 0:
                a[10] = .02
                run.logrow(p.name+"_"+a[0],"G6","Uiso","未给出正 Uiso，起始固定值 0.020 Å²")
        run.initial[p.name] = dict(inverse=np.linalg.inv(lat.cell2AB(p.data["General"]["Cell"][1:7])[0]),
                                   cell=list(p.data["General"]["Cell"][1:8]),sites=[list(a[3:7]) for a in p.data["Atoms"]])
    absorption = absorption_preflight(h,g.phases())
    save(dest/"absorption_preflight.json",absorption)
    run.logrow("Brindley","G1","absorption",absorption["status"])
    inputs = {f.name:digest(f) for f in [path, *cifs, ipath]}
    save(dest/"inputs.json",dict(files=inputs, job=job, md_grid=GRID, shift_um=[-500,500],
                                 shared_u_A2=[.008,.035], size_um=[.01,2], microstrain=[.1,95000]))
    scale(g)
    g.set_Controls("cycles",0)
    g.save()
    g.refine(makeBack=False)
    g = P(str(seed))
    save(dest/"geometry.json",geometry(g,cifs[0].stem if mode=="layered" else None))
    initial_breadth = seed_lebail(g)
    run.logrow("lebail_seed","G3","background,breadth",f"实测峰宽初始化各向同性微应变 {initial_breadth:.6g}")
    g.set_Controls("cycles",20)
    g.save()
    firstlb = work/"first_lebail.gpx"
    run.extract(seed,firstlb)
    seedlb = work/"lebail_profile.gpx"
    copyfile(firstlb,seedlb)
    try:
        g = P(str(seedlb))
        position(g)
        h = g.histogram(0)
        h.data["Sample Parameters"]["Scale"][1] = False
        for p in g.phases():
            hap(p,h)["Scale"][1] = False
        h.set_refinements({"Instrument Parameters":["W","Y"]})
        g.save()
        g.do_refinements()
        g = P(str(seedlb))
        for _ in range(2):
            rv = g.data["Covariance"]["data"]["Rvals"]
            if rv.get("converged") or rv.get("SVD0") or g.get_Frozen():
                break
            g.do_refinements()
            g = P(str(seedlb))
        c = g.data["Covariance"]["data"]
        if not c["Rvals"].get("converged") or c["Rvals"].get("SVD0") or g.get_Frozen():
            raise GateError("Le Bail 几何收敛/奇异/触界",dict(converged=bool(c["Rvals"].get("converged")),
                            SVD0=int(c["Rvals"].get("SVD0",0)),frozen=list(map(str,g.get_Frozen()))),
                            dict(converged=True,SVD0=0,frozen=[]),"Le Bail 几何优化未通过收敛门禁")
        check(g,run.initial,False)
        native_metrics(g)
        run.logrow("lebail_geometry","G3","cell,shift","Tier 0 几何对照通过",met=native_metrics(g),status="baseline")
    except Exception as exc:
        run.logrow("lebail_geometry","G3","cell,shift",exc,False,endpoint(P,seedlb),gate=failure_gate(exc,{}))
        seedlb = firstlb
    floor = dest/"tier0_lebail.gpx"
    tier0 = run.extract(seedlb,floor,False)
    base = work/"struct_start.gpx"
    copyfile(floor,base)
    g = P(str(base))
    for p in g.phases():
        p.set_refinements({"LeBail":False,"Cell":False})
    h = g.histogram(0)
    h.clear_refinements({"Sample Parameters":["Shift"]})
    h.clear_refinements({"Instrument Parameters":["W","Y"]})
    scale(g)
    g.data["Controls"]["data"]["newLeBail"] = False
    g.set_Controls("cycles",24)
    g.save()
    state = run.trial(base,"background","G2","background,scale",lambda g:None)
    if not state:
        raise ValueError("结构尺度/背景基线未通过，请查看 reports/iteration_log.csv")
    state = run.trial(state[0],"cell_shift","G3","cell,shift",position,state[1]["rwp"]) or state
    origin = dest/"final_no_PO.gpx"
    copyfile(state[0],origin)
    copyfile(state[0].with_suffix(".lst"),origin.with_suffix(".lst"))
    run.logrow("final_no_PO","G7","HAP","保存无取向基线",met=state[1],status="baseline")
    texture = {"decision":"none"}
    primary = cifs[0].stem
    if mode == "layered":
        def md(g, r, active):
            p = g.phase(primary)
            hap(p,g.histogram(0))["Pref.Ori."][:4] = ["MD",r,active,[0,0,1]]
            bounds(g,f"{p.id}:0:MD",.08,3.)
        best = None
        for i,r in enumerate(GRID):
            def fixed(g):
                for p in g.phases():
                    p.set_refinements({"Cell":False})
                g.histogram(0).clear_refinements({"Sample Parameters":["Shift"]})
                md(g,r,False)
            trial = run.trial(origin,f"md_grid_{i:02}","G8","MD,scale",fixed)
            if trial and (best is None or trial[1]["rwp"] < best[1]):
                best = r, trial[1]["rwp"]
        if best:
            for row in run.trace.rows:
                if row["candidate_name"].startswith("md_grid_") and row["status"]=="baseline":
                    r=GRID[int(row["candidate_name"].split("_")[-1])]
                    selected=r==best[0]
                    run.trace.change(row["candidate_name"],"baseline" if selected else "rejected",
                                     f"固定 MD r={r:g}；"+("选作自由精修初值" if selected else "其他格点全谱残差更低"),
                                     "Rwp (%)",row["Rwp"],best[1])
            def free(g):
                position(g)
                md(g,best[0],True)
            trial = run.trial(origin,"md_native","G8","HAP MD,geometry",free,state[1]["rwp"])
            if not trial:
                trial = run.trial(origin,"md_fixed","G8","HAP MD,geometry",
                                  lambda g:md(g,best[0],False),state[1]["rwp"])
            if trial:
                state = trial
                texture["decision"]="single_md"
    modes = ("W_Y","size","strain","axial") if mode=="layered" else ("W_Y","size","strain")
    if len(cifs)>1:
        modes += ("phase_strain",)
    choices = [state]
    for widthmode in modes:
        trial = run.trial(state[0], "width_"+widthmode, "G5", "profile/breadth",
                          lambda g:width(g,widthmode),state[1]["rwp"])
        if trial:
            choices.append(trial)
    state = min(choices,key=lambda s:s[1]["rwp"])
    for candidate,met in choices[1:]:
        win=candidate==state[0]
        run.trace.change(candidate.stem,"accepted" if win else "rejected",
                         "选用合格峰宽模型" if win else "另一个合格模型的全谱残差更低",
                         "Rwp (%)",met["rwp"],state[1]["rwp"])
    if mode=="layered" and state[0].stem.startswith("width_") and state[0].stem!="width_size":
        state = run.trial(state[0],"width_plus_size","G5","isotropic size",
                          lambda g:width(g,"size"),state[1]["rwp"]) or state
    state = run.trial(state[0],"shared_u","G6","phase-shared Uiso",shared_u,state[1]["rwp"]) or state
    ranked = sorted(run.endpoints,key=lambda item:item[1]["rwp"])
    if texture["decision"]=="single_md":
        # A barely identifiable breadth term can destabilize the reference comparison.
        # Qualify the best remaining MD checkpoints before duplicating the primary phase.
        for index,(candidate,metrics) in enumerate(ranked):
            g = P(str(candidate))
            po = hap(g.phase(primary),g.histogram(0))["Pref.Ori."]
            if po[1]==1. and not po[2]:
                continue
            _,qualification = certify(run,candidate,"single_"+str(index))
            if qualification["passed"]:
                state = candidate,metrics
                break
            run.trace.change(candidate.stem,"rollback","本候选的原生复算未通过，测试下一检查点",
                             "原生复算 ΔRwp (pp)",qualification.get("delta_rwp_pp",qualification.get("reason")),"|Δ| <0.05，满秩且无触界")
        else:
            texture = {"decision":"none"}
            state = origin,inspect(P(str(origin)),run.initial)
    single = state
    if texture["decision"]=="single_md":
        def audit(name,row,path):
            run.logrow(name,"G8","MD,complementary weights",row.get("reason_cn","双组分数值审查")+("；"+row["detail"] if row.get("detail") else ""),
                       row["ok"],row,status=row["status"],gate=(row["trigger_param"],row["measured_value"],row["threshold"]))
        chosen, texture = recover_texture(P,state[0],dest/"texture",audit,lambda g:check(g,run.initial),relative_receipt=True)
        if chosen != state[0]:
            state = chosen, inspect(P(str(chosen)),run.initial)
        run.logrow("texture_selection","G8","MD,weights",texture["decision"],met=state[1])
    final = dest/"final.gpx"
    fallbacks = list(dict.fromkeys([state[0],single[0],*(s[0] for s in ranked),origin]))
    for index, candidate in enumerate(fallbacks):
        copyfile(candidate,final)
        copyfile(candidate.with_suffix(".lst"),dest/"final.lst")
        m,native = certify(run,final,str(index))
        if index:
            g = P(str(candidate))
            po = hap(g.phase(primary),g.histogram(0))["Pref.Ori."]
            texture = {"decision":"retained_single" if po[1]!=1. or po[2] else "none"}
        if native["passed"]:
            break
    save(dest/"native.json",native)
    # Matched extraction duplicates the final geometry/profile. Retain original Tier 0 separately.
    matched = paired(final,dest/"matched_lebail.gpx")
    run.logrow("matched_lebail","G3","终版同条件配对 Le Bail",matched["warning"] or matched["method"],
               met=matched,status="baseline",gate=("末轮 |ΔRwp| (pp)",abs(matched["delta_last_pp"]),"<0.01"),
               diagnostic=matched.get("diagnostic"))
    from spherical import compare,should_try
    gap=m["rwp"]-matched["rwp"]
    trigger=should_try(mode,gap,matched["warning"],texture["decision"]!="none") and native["passed"]
    run.logrow("SH_gate","G8","条件球谐对照","进入 SH2/SH4 对照" if trigger else "未满足强织构对照条件",
               met=m,status="baseline",gate=("结构 − 配对 Le Bail (pp)",gap,"强织构、有效标尺、复算通过且 >4.0"))
    if trigger:
        sh_start=single[0] if texture["decision"].startswith("adopted") else candidate
        promoted=compare(run,sh_start,final,m,certify)
        if promoted:
            winner,m,native=promoted
            copyfile(winner,final)
            copyfile(winner.with_suffix(".lst"),dest/"final.lst")
            texture={"decision":winner.stem}
            matched=paired(final,dest/"matched_lebail.gpx")
            run.logrow("matched_lebail_"+winner.stem,"G3","终版同条件配对 Le Bail",matched["warning"] or matched["method"],
                       met=matched,status="baseline",gate=("末轮 |ΔRwp| (pp)",abs(matched["delta_last_pp"]),"<0.01"))
            save(dest/"native.json",native)
    run.logrow("final","G12","终版交付","终版结构与活动变量复算门禁",native["passed"],m,
               gate=("原生复算 ΔRwp (pp)",native.get("delta_rwp_pp"),"|Δ| <0.05"))
    return publish(dest,P(str(final)),m,path,tier0,matched,native,absorption,texture,start,run.initial)
