/* The analysis workbench keeps its sample order, display state and results local
   to this page. Scientific values come from the offline calculation service. */
(() => {
    "use strict";
    const get = id => document.getElementById(id);
    const palette = ["#D99018","#2B7BBA","#2F9B7A","#D95B6A","#7C60B8","#C86432"];
    const sources = {cu:[1.5406,1.5444], co:[1.78897,1.79285], mo:[.70930,.71359]};
    const number = (value, digits=3) => Number.isFinite(value) ? value.toFixed(digits) : "—";
    const shortName = name => name.replace(/\.[^.]+$/, "");
    let host, services, chart, library, runtimeOnline = false;
    let samples = [], activeId = "", references = [], refLabel = "", refSource = "", referenceRange = null, refEdited = false, refSeq = 0;
    let section = "fit", display = "stacked", processing = false, hasStarted = false;
    let requestVersion = 0, plotSequence = 0, seenFiles = "", seenPhases = "";
    let autoRange = true, autoWindow = true, fitRows = [], textureRows = [];
    let fitConditions = null, textureConditions = null;
    const dataCache = new Map();
    const accepted = () => samples.filter(row => row.checked);

    function node(tag, cls, text) {
        const e=document.createElement(tag);
        if(cls)e.className=cls;
        if(text!==undefined)e.textContent=text;
        return e;
    }
    function button(label, title, fn, cls="") {
        const b=node("button",cls,label);
        b.type="button"; b.title=title; b.setAttribute("aria-label",title);
        b.onclick=()=>Promise.resolve().then(fn).catch(fail);
        return b;
    }
    function bind(id, fn, type="click") {
        get(id).addEventListener(type, e=>Promise.resolve().then(()=>fn(e)).catch(fail));
    }
    function status(text, error=false) {
        get("qaStatus").textContent=text;
        get("qaStatus").classList.toggle("error",error);
    }
    function diagnose(detail,name){
        const box=get("qaDiagnosis");
        box.replaceChildren(...(detail?[services.errorCard(detail,name,"input")]:[]));box.hidden=!detail;
    }
    function fail(e) {
        status(e.message||String(e),true);
        services.notify(e);
    }
    function value(id, label) {
        const el=get(id), n=el.valueAsNumber;
        if(!Number.isFinite(n)||!el.checkValidity())throw Error("请填写有效的"+label+"。");
        return n;
    }
    function pair(lo, hi, label) {
        const low=value(lo,label+"起点"), high=value(hi,label+"终点");
        if(!(low<high&&low>=0&&high<180))throw Error(label+"须满足 0° ≤ 起点 < 终点 < 180°。");
        return [low,high];
    }
    function wave() {
        const wavelength=value("qaWave","波长"),strip_ka2=get("qaStrip").checked;
        const lambda2=strip_ka2?value("qaWave2","Kα₂ 波长"):Number(get("qaWave2").value)||1.5444;
        const ratio=strip_ka2?value("qaRatio","Kα₂ 强度比"):Number(get("qaRatio").value)||.5;
        if(strip_ka2&&(lambda2<=wavelength||ratio<=0||ratio>=1))throw Error("Kα₂ 波长须大于 λ₁，强度比须在 0 与 1 之间。");
        return {wavelength,strip_ka2,lambda2,ratio};
    }
    function touch(what="both") {
        requestVersion++;
        if(what!=="texture"){fitRows=[];fitConditions=null;}
        if(what!=="fit"){textureRows=[];textureConditions=null;}
        status("");renderResults();controls();
    }
    function controls(){
        const checked=accepted(), phase=get("qaPhase").value, ready=runtimeOnline&&!processing;
        let hint="";
        if(!checked.some(s=>s.data))hint="请先导入并勾选可读取的谱图。";
        else {
            try { currentRequest(); } catch(error) { hint=error.message; }
        }
        get("qaRun").disabled=!ready||!!hint;
        get("qaRun").title=hint;
        get("qaRun").lastElementChild.textContent=processing?"正在计算…":section==="fit"?"批量拟合":"计算取向指标";
        get("qaTransfer").disabled=services.temporary()||!ready||!samples.some(s=>s.id===activeId);
        get("qaTransfer").title=activeId?"当前样品 · "+(samples.find(s=>s.id===activeId)?.name||"")+(phase?" · 携带 CIF":""):"请先选择样品";
        get("qaReloadRef").disabled=!ready||!phase;
        get("qaCsv").disabled=get("qaXlsx").disabled=!ready||(!fitRows.length&&!textureRows.length);
        get("qaRefCount").textContent=references.length+" 个反射 · TC 选中 "+references.filter(r=>r.tc_selected!==false).length+" 个";
        get("qaTcAll").disabled=get("qaTcNone").disabled=!references.length;
        for(const id of ["qaAddCif","qaExample"])get(id).disabled=!runtimeOnline||services.temporary();
        get("qaCount").textContent=checked.length+" / "+samples.length;
    }
    function setActive(id) {
        activeId=id;
        for(const tr of get("qaSamples").children){
            tr.classList.toggle("active",tr.dataset.id===id);
            tr.querySelector(".qa-short")?.setAttribute("aria-current",String(tr.dataset.id===id));
        }
        for(const tr of get("qaResults").querySelectorAll("tr[data-id]"))tr.classList.toggle("qa-focus",tr.dataset.id===id);
        controls();
    }
    function rename(sample,element) {
        const input=node("input","qa-alias");input.value=sample.name;input.maxLength=100;
        input.setAttribute("aria-label","样品简称");element.replaceWith(input);input.focus();input.select();
        let done=false;
        function finish(save) {
            if(done)return;done=true;
            if(save&&input.value.trim()&&input.value.trim()!==sample.name){sample.name=input.value.trim();touch();}
            renderSamples();paint();
        }
        input.onblur=()=>finish(true);input.onkeydown=e=>{
            if(e.key==="Enter"||e.key==="Escape"){e.preventDefault();finish(e.key==="Enter");}
        };
    }
    function move(from,to) {
        if(from<0||to<0||from>=samples.length||to>=samples.length||from===to)return;
        samples.splice(to,0,samples.splice(from,1)[0]);touch();renderSamples();paint();
    }
    function renderSamples() {
        const list=get("qaSamples");list.replaceChildren();
        if(!samples.length)list.append(node("p","emptySmall","尚未导入实验谱图"));
        for(const [i,s] of samples.entries()){
            const row=node("div","qa-sample"+(s.id===activeId?" active":""));row.dataset.id=s.id;row.draggable=true;
            row.ondragstart=e=>{e.dataTransfer.setData("application/x-aprxrd-sample",s.id);e.dataTransfer.effectAllowed="move";};
            row.ondragover=e=>{if(e.dataTransfer.types.includes("application/x-aprxrd-sample"))e.preventDefault();};
            row.ondrop=e=>{const id=e.dataTransfer.getData("application/x-aprxrd-sample");if(id){e.preventDefault();e.stopPropagation();move(samples.findIndex(r=>r.id===id),i);}};
            const check=node("input");check.type="checkbox";check.checked=s.checked;check.setAttribute("aria-label","显示 "+s.name);
            check.onchange=()=>{s.checked=check.checked;touch();loadPatterns().catch(fail);};
            const dot=node("span","qa-dot qa-color-"+s.color), name=button(s.name,s.name+" · "+s.filename,async()=>{
                setActive(s.id);
                if(!services.temporary())await services.api("/api/recent",{id:s.id});
            },"qa-short");
            name.setAttribute("aria-current",String(s.id===activeId));
            name.ondblclick=()=>rename(s,name);
            const actions=node("span","qa-rowactions"),up=button("↑","上移 "+s.name,()=>move(i,i-1)),down=button("↓","下移 "+s.name,()=>move(i,i+1));
            up.disabled=i===0;down.disabled=i===samples.length-1;
            actions.append(button("✎","编辑简称 "+s.name,()=>rename(s,name)),up,down);
            if(!services.temporary())actions.append(button("×","删除工作区副本 "+s.filename,()=>services.removePattern({id:s.id,name:s.filename})));
            row.append(check,dot,name,actions);list.append(row);
        }
        renderReferenceSelector();controls();
    }
    function renderReferenceSelector() {
        const s=get("qaRefCenter"),prev=s.value;
        s.replaceChildren(new Option("本批首个样品","first"),new Option("输入已知峰位","manual"));
        for(const r of references.filter(r=>r.two_theta>0&&r.i0>0))s.add(new Option(
            "("+[r.h,r.k,r.l].join(" ")+") · "+number(r.two_theta)+"°","ref:"+r.two_theta));
        if([...s.options].some(o=>o.value===prev))s.value=prev;
        get("qaManualCenterBox").hidden=s.value!=="manual";
    }
    function sync(db) {
        if(!host)return;
        library=db;runtimeOnline=!!db.token;
        const fileSig=JSON.stringify(db.patterns.map(s=>[s.id,s.size])), phaseSig=JSON.stringify(db.phases.map(s=>[s.id,s.name,s.available]));
        get("qaMissing").hidden = !db.phases.concat(db.instruments).some(p=>!p.available)
            && !db.settings.recent.some(id=>!db.patterns.some(p=>p.id===id));
        if(fileSig!==seenFiles){
            const available=new Set(db.patterns.map(s=>s.id)),removed=samples.some(s=>s.checked&&!available.has(s.id));
            for(const s of samples.filter(s=>!available.has(s.id))){
                for(const key of dataCache.keys())if(key.startsWith(s.id+"|"))dataCache.delete(key);
            }
            samples=samples.filter(s=>available.has(s.id));
            for(const f of db.patterns)if(!samples.some(s=>s.id===f.id))samples.push({id:f.id,filename:f.name,name:shortName(f.name),
                checked:false,color:samples.length%palette.length,data:null});
            if(!samples.some(s=>s.id===activeId))activeId=samples[0]?.id||"";
            seenFiles=fileSig;if(removed){touch();loadPatterns().catch(fail);}renderSamples();
        }
        if(phaseSig!==seenPhases){
            const s=get("qaPhase"),prev=s.value;s.replaceChildren(new Option("手动参考表 / 不选 CIF",""));
            for(const f of db.phases.filter(p=>p.available))s.add(new Option(selectText(f.name.replace(/\.cif$/i,"")),f.id));
            if(db.phases.some(f=>f.id===prev && f.available))s.value=prev;
            else if(prev)loadReference().catch(fail);
            seenPhases=phaseSig;
        }
        controls();
    }
    function updateBounds() {
        const rows=accepted().filter(s=>s.data?.x.length);
        if(!rows.length)return;
        if(autoRange) {
            const lo=Math.max(...rows.map(s=>s.data.x[0])),hi=Math.min(...rows.map(s=>s.data.x.at(-1)));
            get("qaRangeL").value=lo<hi?lo:""; get("qaRangeH").value=lo<hi?hi:"";
        }
        if(autoWindow) {
            const {x,y}=rows[0].data;
            let ix=0;for(let i=1;i<y.length;i++)if(y[i]>y[ix])ix=i;
            const half=Math.min(.6,(x.at(-1)-x[0])/10);
            get("qaRoiL").value=Number(Math.max(x[0],x[ix]-half).toFixed(5));
            get("qaRoiH").value=Number(Math.min(x.at(-1),x[ix]+half).toFixed(5));
        }
    }
    async function loadPatterns() {
        const version=++plotSequence, conditions=wave(), key=JSON.stringify(conditions),rows=accepted();
        for(const s of rows){
            const cacheKey=s.id+"|"+key;
            if(!dataCache.has(cacheKey)){
                const work=services.api("/api/analysis/pattern",{id:s.id,...conditions}).catch(error=>{dataCache.delete(cacheKey);throw error;});
                dataCache.set(cacheKey,work);
            }
            try {
                const data=await dataCache.get(cacheKey);
                if(version!==plotSequence)return;
                s.data={x:data.x,y:data.y};s.error="";
            }catch(error){
                if(version!==plotSequence)return;
                s.data=null;s.error=error.message;
            }
        }
        if(version!==plotSequence)return;
        updateBounds();paint();controls();
        const failed=rows.filter(s=>s.error);
        diagnose(failed[0]?.error,failed[0]?.filename);
        if(failed.length)status(failed.map(s=>s.name+" · "+s.error).join("；"),true);
    }
    function roi() {
        const lo=get("qaRoiL").valueAsNumber,hi=get("qaRoiH").valueAsNumber;
        return Number.isFinite(lo)&&Number.isFinite(hi)&&lo<hi?[lo,hi]:null;
    }
    function paint() {
        if(!chart)return;
        const shown=accepted().filter(s=>s.data);
        const patterns=shown.map(s=>{
            const f=fitRows.find(r=>r.id===s.id&&r.ok);let fitted=null,peaks=[];
            if(f?.curve){
                fitted={x:f.curve.x,y:f.curve.calculated};
                let near=0;for(let i=1;i<fitted.x.length;i++)if(Math.abs(fitted.x[i]-f.center)<Math.abs(fitted.x[near]-f.center))near=i;
                if(fitted.x.length)peaks=[{x:f.center,y:fitted.y[near]}];
            }
            return {id:s.id,name:s.name,color:palette[s.color],x:s.data.x,observed:s.data.y,fitted,peaks};
        });
        const sticks=references.filter(r=>Number.isFinite(r.two_theta)&&Number.isFinite(r.i0)&&r.i0>0)
            .map(r=>({h:r.h,k:r.k,l:r.l,x:r.two_theta,intensity:r.i0}));
        chart.setData({patterns,references:sticks.length?[{id:"ref",name:refLabel||"手动参考",sticks}]:[]});
        const range=roi();if(range)chart.setPeakWindow(...range);else chart.setPeakWindow(null);
        if(display==="overlay"&&range)chart.setRange(...range);
        get("qaWelcome").hidden=!!patterns.length;
    }
    function setDisplay(next) {
        display=next;chart.setMode(next);
        get("qaStack").setAttribute("aria-pressed",String(next==="stacked"));
        get("qaOverlay").setAttribute("aria-pressed",String(next==="overlay"));get("qaGapBox").hidden=next!=="stacked";
        const r=roi();if(next==="overlay"&&r)chart.setRange(...r);else chart.fit();
    }
    function renderRefRows() {
        const table=get("qaRefBody");table.replaceChildren();
        const manual=get("qaFamily").value==="manual";
        host.querySelector("th.qa-target-col").hidden=!manual;
        for(const [index,r] of references.entries()){
            const tr=node("tr");
            if(r.overlap)tr.title="重叠反射：计算时按参考表的重叠信息处理。";
            for(const [key,label,checked] of [["manual_target","目标",r.manual_target===true],["tc_selected","Harris TC",r.tc_selected!==false]]){
                const td=node("td"),check=node("input");check.type="checkbox";check.checked=checked;
                check.setAttribute("aria-label","反射 "+(index+1)+" "+label);
                if(key==="manual_target")td.hidden=!manual;
                check.onchange=()=>{r[key]=check.checked;touch("texture");};td.append(check);tr.append(td);
            }
            for(const [key,label] of Object.entries({h:"h",k:"k",l:"l",two_theta:"2θ",i0:"I₀"})){
                const td=node("td"),input=node("input");input.type="number";input.step=["h","k","l"].includes(key)?"1":"any";
                input.value=r[key]??"";input.setAttribute("aria-label","参考峰 "+(index+1)+" "+label);
                input.onchange=()=>{
                    if(!input.checkValidity()){input.reportValidity();return;}
                    r[key]=Number.isFinite(input.valueAsNumber)?input.valueAsNumber:null;refEdited=true;
                    if(["h","k","l"].includes(key)){delete r.equivalents;delete r.overlap;}
                    touch("texture");if(get("qaRefCenter").value.startsWith("ref:"))touch("fit");
                    renderReferenceSelector();paint();
                };td.append(input);tr.append(td);
            }
            const td=node("td");td.append(button("×","删除第 "+(index+1)+" 个参考峰",()=>{
                references.splice(index,1);refEdited=true;touch("texture");if(get("qaRefCenter").value.startsWith("ref:"))touch("fit");
                renderRefRows();paint();
            },"qa-remove"));tr.append(td);table.append(tr);
        }
        renderReferenceSelector();controls();
    }
    async function loadReference(extend=false) {
        const seq=++refSeq, id=get("qaPhase").value;
        if(!id){references=[];refLabel="";refSource="";referenceRange=null;refEdited=false;get("qaRefStatus").textContent="";touch("texture");renderRefRows();paint();return;}
        const range=pair("qaRangeL","qaRangeH","参考扫描范围");
        if(extend&&referenceRange){
            range[0]=Math.min(range[0],referenceRange[0]);range[1]=Math.max(range[1],referenceRange[1]);
        }
        get("qaRefStatus").textContent="正在读取 CIF…";
        try {
            const answer=await services.api("/api/analysis/reference",{id,wavelength:wave().wavelength,range});
            if(seq!==refSeq||get("qaPhase").value!==id)return;
            if(extend&&referenceRange){
                // CIF intensities may have been normalized to a different maximum in
                // the expanded range. Rebase new values against the original CIF scale.
                const common=(answer.rows||[]).find(r=>r.two_theta>=referenceRange[0]&&r.two_theta<=referenceRange[1]&&r.i0>0
                    &&references.some(p=>p.baseI0>0&&Math.abs(p.baseAngle-r.two_theta)<1e-6));
                if(!common)throw Error("原参考表与扩展范围没有共用的标定峰，请点击「从 CIF 生成」重新生成参考表。");
                const match=references.find(p=>p.baseI0>0&&Math.abs(p.baseAngle-common.two_theta)<1e-6);
                const factor=match.baseI0/common.i0;
                for(const r of answer.rows)if(r.two_theta<referenceRange[0]||r.two_theta>referenceRange[1]){
                    references.push({...r,i0:r.i0*factor,baseI0:r.i0*factor,baseAngle:r.two_theta});
                }
                references.sort((a,b)=>a.two_theta-b.two_theta);
            }else{
                references=(answer.rows||[]).map(r=>({...r,baseI0:r.i0,baseAngle:r.two_theta}));refEdited=false;
            }
            refLabel=library.phases.find(p=>p.id===id)?.name||"CIF";refSource=answer.source||"CIF";referenceRange=range;
            touch("texture");if(get("qaRefCenter").value.startsWith("ref:"))touch("fit");renderRefRows();paint();
            const msg=(Array.isArray(answer.notes)?answer.notes:[answer.notes]).filter(Boolean).join(" ");
            get("qaRefStatus").textContent=refSource+" · "+references.length+" 个反射";get("qaRefStatus").title=msg;
        }catch(e){
            if(seq===refSeq){
                // A failed replacement must not leave the previous CIF or wavelength on the chart.
                if(!extend){
                    references=[];refLabel="";refSource="";referenceRange=null;refEdited=false;
                    touch();renderRefRows();paint();
                }
                get("qaRefStatus").textContent=e.message;diagnose("无法读取 CIF："+e.message,library.phases.find(p=>p.id===id)?.name||"CIF");
            }
            throw e;
        }
    }
    function currentRequest() {
        const common={samples:accepted().map(({id,name})=>({id,name})),...wave(),cif:get("qaPhase").value};
        if(section==="fit"){
            const v=get("qaRefCenter").value;
            return {...common,roi:pair("qaRoiL","qaRoiH","特征峰窗口"), reference:v==="manual"?value("qaManualCenter","参考峰位"):v.startsWith("ref:")?Number(v.slice(4)):null,
                instrument_fwhm:value("qaIB","仪器 FWHM"),scherrer_k:value("qaK","Scherrer 形状因子")};
        }
        const family=get("qaFamily").value;
        const explicit_hkls=family==="manual"?references.filter(r=>r.manual_target).map(r=>[r.h,r.k,r.l]):[];
        if(family==="manual"&&!explicit_hkls.length)throw Error("请在「目标」列勾选至少一个反射。");
        if(!references.length||!references.every(r=>[r.h,r.k,r.l].every(Number.isInteger)&&[r.h,r.k,r.l].some(Boolean)&&r.two_theta>0&&r.two_theta<180&&r.i0>0))
            throw Error("请把参考反射表的 h、k、l、2θ 和正的 I₀ 填写完整。");
        return {...common,reflections:references.map(r=>({...r})),range:pair("qaRangeL","qaRangeH","取向计算范围"),
            family,explicit_hkls,method:get("qaIntensity").value};
    }
    async function run() {
        if(processing)return;
        const kind=section;processing=true;controls();
        try {
            if(kind==="texture"&&get("qaPhase").value&&referenceRange){
                const [lo,hi]=pair("qaRangeL","qaRangeH","取向计算范围");
                if(lo<referenceRange[0]||hi>referenceRange[1])await loadReference(true);
            }
            if(kind!==section)return;
            const body=currentRequest(),version=requestVersion;
            if(!body.samples.length)throw Error("请勾选至少一个样品。");
            status("正在分析 "+body.samples.length+" 个样品…");
            const answer=await services.api("/api/analysis/"+kind,body);
            if(version!==requestVersion){status("参数已改变，请按当前设置重新计算。");return;}
            const rows=answer.rows||[],ok=rows.filter(row=>row.ok).length;
            if(kind==="fit"){fitRows=rows;fitConditions=body;}else{textureRows=rows;textureConditions=body;}
            renderResults();paint();status(ok+" / "+rows.length+" 个样品完成"+(ok<rows.length?"，请查看表内原因。":"。"));
        }finally{processing=false;controls();}
    }
    function buildTable(labels) {
        const t=node("table","qa-table"),row=t.createTHead().insertRow();
        for(const title of labels){const th=node("th","",title);th.scope="col";row.append(th);}
        return [t,t.createTBody()];
    }
    function writeRow(body,vals,id,explanation="") {
        const tr=body.insertRow();
        if(id){tr.dataset.id=id;tr.classList.toggle("qa-focus",id===activeId);tr.onclick=()=>setActive(id);}
        for(const v of vals){
            const cell=tr.insertCell();cell.textContent=v;
            if(explanation&&v===explanation)cell.className="qa-alert";
        }
        return tr;
    }
    function renderResults() {
        if(!host)return;
        const out=get("qaResults");out.replaceChildren();
        const fit=section==="fit", detailed=get("qaMoreColumns").checked;
        const results=fit?fitRows:textureRows;
        get("qaOutputTitle").textContent=fit?"特征峰拟合结果":"择优取向结果";
        const headers=fit?["样品","峰位 2θ (°)","Δ2θ (°)","FWHM (°)"]:["样品","Lotgering F","最大 TC (hkl)"];
        if(detailed)headers.push(...(fit?["d (Å)","D (nm)","R²"]:["P","P₀"]));
        const [table,body]=buildTable([...headers,"状态"]);
        table.classList.add("qa-summary");out.append(table);
        for(const s of accepted()){
            const r=results.find(row=>row.id===s.id),notes=[],cells=[s.name];
            if(fit){
                cells.push(number(r?.center,4),number(r?.delta_2theta,4),number(r?.fwhm,4));
                if(detailed)cells.push(number(r?.d_angstrom,4),number(r?.scherrer_nm,2),number(r?.r_squared,4));
                if(r?.ok)notes.push(...(r.warnings||[]));
            }else{
                const tc=(r?.rows||[]).filter(p=>Number.isFinite(p.tc)).sort((a,b)=>b.tc-a.tc)[0];
                cells.push(number(r?.f,4),tc?number(tc.tc,3)+" ("+[tc.h,tc.k,tc.l].join(" ")+")":"—");
                if(detailed)cells.push(number(r?.p,4),number(r?.p0,4));
                notes.push(...[r?.f_reason,r?.tc_reason].filter(Boolean));
            }
            if(r&&!r.ok&&!notes.length)notes.push(r.reason||"计算失败");
            const note=[...new Set(notes)].join(" ");
            const state=!r?"待计算":!r.ok?"无法计算":note?"需复核":fit?"已拟合":"已计算";
            const row=writeRow(body,[...cells,state],s.id);
            row.cells[0].title=s.name+" · "+s.filename;
            if(note){
                const detail=node("details","qa-state");
                detail.append(node("summary","",state),node("p","",note));
                row.lastElementChild.replaceChildren(detail);
            }
        }
        if(!accepted().length)out.append(node("p","emptySmall","勾选样品后可查看结果。"));
        if(fit&&fitConditions){
            const c=fitConditions;out.append(node("p","qa-note","峰窗口 "+c.roi.join(" – ")+"° · Δ2θ 参考 "+(c.reference===null?"本批首个样品":c.reference+"°")+" · Scherrer K "+c.scherrer_k));
        }
        if(!fit&&textureRows.length){
            for(const r of textureRows){
                const detail=node("details");
                detail.append(node("summary","",r.name+" · 各反射 Harris TC"));
                const [t,b]=buildTable(["h k l","2θ (°)","I","I₀","TC(hkl)","标记"]);
                for(const p of r.rows||[]){const note=p.reason||(!p.ok?"不可用":p.target?"目标族":"");writeRow(b,[[p.h,p.k,p.l].join(" "),number(p.two_theta,3),number(p.intensity,2),number(p.i0,2),number(p.tc,4),note],null,p.ok?"":note);}
                detail.append(t);out.append(detail);
            }
        }
    }
    async function exportTable(format) {
        const lean=fitRows.map(({curve,...row})=>row);
        const payload={format,fit:lean,texture:textureRows,samples:accepted().map(({id,name})=>({id,name})),reflections:references,
            conditions:{...fitConditions,...textureConditions,fit:fitConditions,texture:textureConditions,
                reference_label:get("qaRefCenter").selectedOptions[0]?.text||"",cif_source:refLabel?refLabel+" · "+refSource+(refEdited?"（已编辑）":""):"手动参考"}};
        const res=await fetch("/api/analysis/export",{method:"POST",headers:{"Content-Type":"application/json","X-Studio-Token":services.exportToken()},body:JSON.stringify(payload)});
        if(!res.ok)throw Error((await res.json()).error||"表格导出失败。");
        const url=URL.createObjectURL(await res.blob()),link=node("a");
        link.href=url;link.download="AprXRD_快速分析."+format;link.click();setTimeout(()=>URL.revokeObjectURL(url),30000);
    }
    function exportState(){
        return {image:accepted().some(s=>s.data),sample:accepted().find(s=>s.id===activeId&&s.data)?.filename};
    }
    async function exportCurve(){
        const s=accepted().find(s=>s.id===activeId&&s.data);
        if(!s)throw Error("请点选需要复制的已显示样品。");
        const {x,y}=s.data,curve=fitRows.find(r=>r.id===s.id&&r.ok)?.curve;
        const data={x,observed:y};
        if(get("qaStrip").checked){
            const raw=await services.api("/api/analysis/pattern",{id:s.id});
            data.observed=raw.y;data.corrected=y;
        }
        if(curve?.x?.length){
            // Local peak fits have no calculated intensity outside their fitted window.
            const index=new Map(curve.x.map((angle,i)=>[angle,i]));
            data.calculated=x.map(angle=>curve.calculated[index.get(angle)]);
            data.difference=x.map(angle=>curve.difference[index.get(angle)]);
        }
        return data;
    }
    function exportImage(format){return format==="png"?chart.exportPng():chart.exportSvg();}
    function analysisTab(kind) {
        if(section!==kind)get("qaMoreColumns").checked=false;
        if(kind==="texture"&&get("qaFamily").value==="manual")get("qaRefPanel").open=true;
        section=kind;get("qaFitInputs").hidden=kind!=="fit";get("qaTexInputs").hidden=kind!=="texture";
        get("qaFitTab").setAttribute("aria-pressed",String(kind==="fit"));get("qaTextureTab").setAttribute("aria-pressed",String(kind==="texture"));
        status("");renderResults();controls();
    }
    function setTool(name) {
        chart.setTool(name);
        for(const b of host.querySelectorAll("[data-qa-tool]"))b.setAttribute("aria-pressed",String(b.dataset.qaTool===name));
    }
    async function importFiles(files) {
        if(services.temporary())return;
        const ids=[],cifs=[];
        let failed=null,filename="";
        try{
            for(const f of files){
                filename=f.name;
                if(!/\.(raw|xy|xye|txt|dat|cif)$/i.test(f.name))throw Error("不支持的文件类型 · "+f.name);
                const saved=await services.api("/api/upload",f,{"X-Filename":encodeURIComponent(f.name)});
                (/\.cif$/i.test(f.name)?cifs:ids).push(saved.id);
            }
        }catch(error){failed=error;throw error;}finally{
            if(ids.length||cifs.length){
                await services.refresh();sync(services.state());
                const ordered=ids.map(id=>samples.find(s=>s.id===id)).filter(Boolean);
                for(const s of ordered)s.checked=true;
                samples=[...samples.filter(s=>!ids.includes(s.id)),...ordered];
                if(ids.length)activeId=ids.at(-1);
                touch();renderSamples();await loadPatterns();
                if(cifs.length){get("qaPhase").value=cifs.at(-1);references=[];renderRefRows();await loadReference();}
            }
            if(failed)diagnose(failed.message,filename);
        }
    }
    async function showExample(id) {
        for(const s of samples)s.checked=s.id===id;
        activeId=id;get("qaPhase").value="";autoWindow=true;autoRange=true;
        analysisTab("fit");touch();renderSamples();await loadReference();await loadPatterns();
    }
    function activate(db) {
        sync(db);
        if(!hasStarted){
            const initial=services.initial();for(const s of samples)if(initial.includes(s.id))s.checked=true;
            activeId=accepted()[0]?.id||samples[0]?.id||"";hasStarted=true;
        }
        renderSamples();renderResults();loadPatterns().catch(fail);
    }
    async function mount(container, bridge) {
        const response=await fetch("/analysis.html",{cache:"no-store"});
        if(!response.ok)throw Error("无法加载快速分析界面。");
        container.innerHTML=await response.text();host=container;services=bridge;
        for(const i of host.querySelectorAll("[data-i]"))i.replaceWith(services.icon(i.dataset.i));
        chart=new window.AprAnalysisPlot(get("qaCanvas"),{onHover:p=>{
            const wavelength=get("qaWave").valueAsNumber;
            const d=p&&p.x>0&&p.x<=180&&wavelength>0?wavelength/(2*Math.sin(p.x*Math.PI/360)):null;
            get("qaCursor").textContent=p?p.sample+" · 2θ "+number(p.x,3)+"° · d "+number(d,4)+" Å · I "+number(p.y,1):"2θ — · d —";
        },onPick:p=>{if(samples.some(s=>s.id===p.id))setActive(p.id);},onPeakWindow:r=>{
            autoWindow=false;get("qaRoiL").value=Number(r.lo.toFixed(5));get("qaRoiH").value=Number(r.hi.toFixed(5));
            touch("fit");paint();setTool("zoom");
        }});
        bind("qaMoreColumns",renderResults,"change");
        bind("qaAddCif",()=>get("qaCif").click());bind("qaExample",services.example);bind("qaTemplate",services.downloadTemplate);
        for(const id of ["qaFiles","qaCif"])bind(id,async e=>{const files=[...e.target.files];e.target.value="";await importFiles(files);},"change");
        bind("qaFitTab",()=>analysisTab("fit"));bind("qaTextureTab",()=>analysisTab("texture"));bind("qaRun",run);
        bind("qaMissing",services.manage);
        bind("qaTransfer",()=>services.handoff(activeId,get("qaPhase").value));
        bind("qaStack",()=>setDisplay("stacked"));bind("qaOverlay",()=>setDisplay("overlay"));
        bind("qaFull",()=>{setTool("zoom");chart.fit();});
        for(const b of host.querySelectorAll("[data-qa-tool]"))b.onclick=()=>setTool(b.getAttribute("aria-pressed")==="true"?"zoom":b.dataset.qaTool);
        bind("qaNorm",()=>chart.setNormalize(get("qaNorm").value),"change");bind("qaGap",()=>chart.setStackGap(Number(get("qaGap").value)),"input");
        chart.setStackGap(Number(get("qaGap").value));
        for(const id of ["qaShowRef","qaShowFits","qaShowPeaks"])bind(id,()=>chart.setLayers({
            peaks:get("qaShowPeaks").checked,references:get("qaShowRef").checked,fitted:get("qaShowFits").checked}),"change");
        bind("qaCsv",()=>exportTable("csv"));bind("qaXlsx",()=>exportTable("xlsx"));
        bind("qaAddRef",()=>{references.push({h:null,k:null,l:null,two_theta:null,i0:null});refEdited=true;touch("texture");renderRefRows();get("qaRefBody").lastElementChild.querySelector("input[type=number]").focus();});
        for(const [id,selected] of [["qaTcAll",true],["qaTcNone",false]])bind(id,()=>{
            for(const ref of references)ref.tc_selected=selected;touch("texture");renderRefRows();
        });
        bind("qaReloadRef",()=>loadReference());
        bind("qaPhase",()=>{references=[];refLabel="";touch();renderRefRows();paint();return loadReference();},"change");
        bind("qaFamily",()=>{get("qaHklBox").hidden=get("qaFamily").value!=="manual";if(!get("qaHklBox").hidden)get("qaRefPanel").open=true;touch("texture");renderRefRows();},"change");
        bind("qaRefCenter",()=>{get("qaManualCenterBox").hidden=get("qaRefCenter").value!=="manual";touch("fit");paint();},"change");
        bind("qaIntensity",()=>touch("texture"),"change");
        for(const id of ["qaIB","qaK","qaManualCenter"])bind(id,()=>{touch("fit");paint();},"change");
        for(const id of ["qaRoiL","qaRoiH"])bind(id,()=>{autoWindow=false;touch("fit");paint();},"change");
        for(const id of ["qaRangeL","qaRangeH"])bind(id,()=>{autoRange=false;touch("texture");},"change");
        const radiation=bridge.state().settings.preferences.quick_radiation;
        if(radiation){
            get("qaSource").value=radiation.source;
            get("qaWave").value=radiation.wave;
            get("qaWave2").value=radiation.wave2;
        }
        async function radiationChanged(refreshRefs) {
            const values=wave();
            services.remember({quick_radiation:{source:get("qaSource").value,wave:values.wavelength,wave2:values.lambda2}});
            touch();dataCache.clear();
            for(const s of samples)s.data=null;
            paint();await loadPatterns();if(refreshRefs&&get("qaPhase").value)await loadReference();
        }
        bind("qaSource",async()=>{
            const v=sources[get("qaSource").value];if(v){get("qaWave").value=v[0];get("qaWave2").value=v[1];}
            await radiationChanged(true);
        },"change");
        bind("qaWave",async()=>{get("qaSource").value="custom";await radiationChanged(true);},"change");
        bind("qaStrip",async()=>{get("qaK2").hidden=!get("qaStrip").checked;await radiationChanged(false);},"change");
        for(const id of ["qaWave2","qaRatio"])bind(id,()=>radiationChanged(false),"change");
        sync(bridge.state());renderSamples();renderRefRows();analysisTab("fit");
    }
    function connection(yes) {if(host){runtimeOnline=yes;controls();}}
    window.AprQuickAnalysis={mount,sync,activate,importFiles,showExample,connection,exportState,exportCurve,exportImage};
})();
