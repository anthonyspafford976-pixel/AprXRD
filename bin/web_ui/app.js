"use strict";
const $ = id => document.getElementById(id);
const ns = "http://www.w3.org/2000/svg";
const glyphs = {
    panel:"M3 4h18v16H3zM9 4v16", more:"M4 12h2m5 0h2m5 0h2",
    minus:"M5 12h14", fit:"M4 9V4h5m6 0h5v5m0 6v5h-5m-6 0H4v-5",
    boxZoom:"M3 7V3h4m3 0h4m3 0h3v4m0 3v4m-4 5h-4m-3 0H3v-4m0-3V9m8 2h6m-3-3v6",
    pan:"M9 12V5a1.5 1.5 0 0 1 3 0v6-8a1.5 1.5 0 0 1 3 0v8-6a1.5 1.5 0 0 1 3 0v7-3a1.5 1.5 0 0 1 3 0v6c0 4-2 6-6 6h-2c-2 0-3-1-4-2l-5-6a1.6 1.6 0 0 1 2.4-2z",
    route:"M4 6h12a3 3 0 0 1 0 6H8a3 3 0 1 0 0 6h12",
    eye:"M2 12s4-7 10-7 10 7 10 7-4 7-10 7-10-7-10-7zm13 0a3 3 0 1 1-6 0 3 3 0 0 1 6 0",
    off:"m3 3 18 18M3 10l-1 2s4 7 10 7c2 0 4-1 5-2m-9-11c1-1 3-1 4-1 6 0 10 7 10 7l-2 3"
};
function icon(key) {
    const svg=document.createElementNS(ns,"svg");
    svg.setAttribute("class","icon"); svg.setAttribute("aria-hidden","true");
    if(glyphs[key]){
        svg.setAttribute("viewBox","0 0 24 24");
        const p=document.createElementNS(ns,"path");
        for(const [k,v] of Object.entries({d:glyphs[key],fill:"none",stroke:"currentColor","stroke-width":"1.7","stroke-linecap":"round","stroke-linejoin":"round"}))p.setAttribute(k,v);
        svg.append(p);
    }else{
        const use=document.createElementNS(ns,"use"); use.setAttribute("href","/icons.svg#"+key); svg.append(use);
    }
    return svg;
}
for(const i of document.querySelectorAll("[data-i]"))i.replaceWith(icon(i.dataset.i));
function el(tag,cls="",text){const n=document.createElement(tag); if(cls)n.className=cls; if(text!==undefined)n.textContent=text; return n;}
function btn(label,action,cls="",glyph){
    const b=el("button",cls); b.type="button";
    if(glyph)b.append(icon(glyph));
    if(label)b.append(document.createTextNode(label));
    b.onclick=()=>Promise.resolve().then(action).catch(notify); return b;
}
function selectText(label){return label.replace(/[₀-₉]/g,c=>String(c.charCodeAt(0)-0x2080));}
function num(v,n=3){return Number.isFinite(v)?v.toFixed(n):"—";}
function clock(s){s=Math.floor(s||0);return String(Math.floor(s/60)).padStart(2,"0")+":"+String(s%60).padStart(2,"0");}
function timestamp(id){const m=/^(\d{4})(\d\d)(\d\d)_(\d\d)(\d\d)/.exec(id);return m?m[1]+"-"+m[2]+"-"+m[3]+" "+m[4]+":"+m[5]:"";}
const modeText={powder:"常规粉末",layered:"层状强织构"};
const fitText={"绿灯":"拟合良好","黄灯":"已收敛 · 建议核图","红灯":"拟合异常"};
const quantText={"绿灯":"定量可参考","黄灯":"定量注意吸收","红灯":"强微吸收预警"};
const colors={"绿灯":"green","黄灯":"yellow","红灯":"red"};
const series={observed:"实测强度",calculated:"计算强度",background:"背景",difference:"差值",reflections:"反射位置"};
const shown={observed:true,calculated:true,background:true,difference:true,reflections:true};
let db={patterns:[],phases:[],instruments:[],history:[],settings:{recent:[],preferences:{}}}, job={state:"idle",results:[]};
let selectedFiles=new Set(), selectedPhases=new Set(), mode="powder", fileId=null, record=null;
let dataset=null,viewSequence=0,traceSequence=0,steps=[],activeTab="setup",traceFilter=false;
let isOnline=false,ended=false,editing=0,posting=false,observedJob="",autoJob="",lastJobKey="",syncTime=0;
let alertTimer=null,treeSignature="",errorDetails="",inputIssue=null,stateSequence=0;
let workMode="refine", analysisReady=null, initialModeSet=false, modeRequest=0;
const refineAliases=new Map();
let refineOrder=[];
const refineName=p=>refineAliases.get(p.id)||p.name;
const busy=()=>["running","queued","stopping"].includes(job.state);
function notify(msg){
    const n=$("notice"); n.textContent=msg?.message||String(msg); n.hidden=false;
    clearTimeout(alertTimer); alertTimer=setTimeout(()=>n.hidden=true,4200);
}
function on(id,action){$(id).addEventListener("click",()=>Promise.resolve().then(action).catch(notify));}
async function api(path,body,extra={}){
    const options={cache:"no-store"};
    if(body!==undefined){
        options.method="POST";
        if(path==="/api/settings"||path==="/api/recent")options.keepalive=true;
        options.headers={"X-Studio-Token":db.token,"Content-Type":body instanceof File?"application/octet-stream":"application/json",...extra};
        options.body=body instanceof File?body:JSON.stringify(body);
    }
    let res;
    try{res=await fetch(path,options);}catch{throw Error("连接不到本地工作站。");}
    const value=await res.json();
    if(!res.ok)throw Error(value.error||"本地服务请求失败。");
    return value;
}
function online(yes){
    isOnline=yes;
    const gsas=db.environment?.available===true;
    $("env").classList.toggle("ready",yes&&gsas);
    $("env").classList.toggle("limited",yes&&!gsas);
    $("env").lastElementChild.textContent=yes?(gsas?"GSAS-II 就绪":"分析就绪"):ended?"工作站已关闭":"服务未连接";
    $("env").title="查看环境与依赖状态";
    if($("dialog").open&&$("dialogTitle").textContent==="环境与依赖状态")showEnvironment();
    window.AprQuickAnalysis?.connection?.(yes);
    controls();
}
function chooseTab(name,focus=false){
    activeTab=name;
    for(const tab of $("tabs").children){
        const on=tab.dataset.panel===name;
        tab.setAttribute("aria-selected",String(on));tab.tabIndex=on?0:-1;
        $(tab.dataset.panel).hidden=!on;
        if(on&&focus)tab.focus();
    }
}
function showDialog(title,content,actions=[]){
    $("dialog").classList.remove("reportDialog");
    $("dialogTitle").textContent=title;
    $("dialogBody").replaceChildren(typeof content==="string"?el("p","",content):content);
    $("dialogActions").replaceChildren(...actions);if(!$("dialog").open)$("dialog").showModal();
}
function confirmDo(title,text,label,action){
    showDialog(title,text,[btn("取消",()=>$("dialog").close(),"btn"),btn(label,async()=>{$("dialog").close();await action();},"primary")]);
}
function showEnvironment(){
    const body=el("div","envDetails"),runtime=db.environment;
    function dependency(title,status,description,level){
        const section=el("section"),heading=el("h3","",title);
        heading.append(badge(status,level));section.append(heading,el("p","",description));body.append(section);
    }
    dependency("谱图分析（开箱可用）",isOnline?"可用":"未连接",
        isOnline?"工作站已连接，可导入谱图、比较峰位和分析取向。当前 Python "+runtime.python+"。":"重新启动工作站 后可检查分析环境。",isOnline?"green":"neutral");
    const available=isOnline&&runtime?.available;
    dependency("Rietveld 全谱精修",available?"就绪":isOnline?"待配置":"未连接",
        available?"已识别 GSAS-II Python，模块位于 "+runtime.gsasii:"全谱精修需要 GSAS-II 自带的 Python。",available?"green":isOnline?"yellow":"neutral");
    if(isOnline&&!available){
        const list=el("ol");
        for(const line of ["在解压后的 AprXRD 文件夹中双击 0_首次使用_环境自检.bat。",
            "若未自动找到环境，按提示输入 GSAS-II 安装目录或其中 python.exe 的完整路径。尚未安装时，先安装 GSAS-II 再运行自检。",
            "自检通过后，从「更多操作」关闭工作站，重新启动工作站，确认顶栏显示「GSAS-II 就绪」。"])list.append(el("li","",line));
        body.append(list);
    }
    showDialog("环境与依赖状态",body);
}
function controls(){
    const canEdit=isOnline&&!ended&&!editing&&!posting;
    $("runBtn").disabled=!canEdit||db.environment?.available===false||busy()||!selectedFiles.size||!selectedPhases.size
        ||db.phases.some(p=>selectedPhases.has(p.id)&&!p.available)
        ||db.instruments.some(p=>p.id===$("instrument").value&&!p.available);
    $("runBtn").lastElementChild.textContent=(posting?"提交中":busy()?"精修中":"开始精修")+" (已选 "+selectedFiles.size+" 个样品)";
    $("batchCount").textContent=selectedFiles.size+" 个";
    $("batchMode").textContent=modeText[mode];
    $("batchPrimary").textContent=mode==="layered"?(phaseName(selectedPhases.values().next().value)):"不适用";
    $("batchInstrument").textContent=db.instruments.find(i=>i.id===$("instrument").value)?.name||"内置 Cu Kα 模板";
    $("selectionHint").textContent=!selectedFiles.size?"在工程栏勾选本批样品。":!selectedPhases.size?"选择至少一个物相或导入 CIF。":"";
    $("selectionHint").hidden=!$("selectionHint").textContent;
    for(const e of $("modes").children)e.setAttribute("aria-pressed",String(e.dataset.mode===mode));
    for(const id of ["openBtn","demoBtn","addCif","menuExample"])$(id).disabled=!canEdit;
    $("openBtn").disabled=!canEdit||!!demoPattern;
    $("modeQuick").disabled=!isOnline;
    $("modeRefine").disabled=!isOnline||!!demoPattern;
    $("menuExample").disabled=!canEdit||!!demoPattern;
    $("exitExample").hidden=!demoPattern;
    if(!$("exportMenu").hidden)exportMenu(true);
}
function removePattern(p){
    confirmDo("删除导入的谱图","删除工作区里的「"+p.name+"」？","删除",async()=>{
        await api("/api/delete",{name:p.name});
        selectedFiles.delete(p.id);refineAliases.delete(p.id);
        if(fileId===p.id&&!record)resetView();
        await refresh();
    });
}
function renamePattern(p){
    const input=el("input","aliasField");input.value=refineName(p);input.maxLength=100;
    input.setAttribute("aria-label","样品显示名");
    const save=()=>{
        const name=input.value.trim();if(!name)return;
        refineAliases.set(p.id,name);$("dialog").close();renderTree();
        if(fileId===p.id){$("plotName").textContent=name;$("plotName").title=name+" · "+p.name;}
    };
    showDialog("修改样品显示名",input,[btn("取消",()=>$("dialog").close(),"btn"),btn("保存",save,"primary")]);
    input.onkeydown=e=>{if(e.key==="Enter")save();};input.focus();input.select();
}
function movePattern(index,delta){
    const next=index+delta;
    [refineOrder[index],refineOrder[next]]=[refineOrder[next],refineOrder[index]];
    selectedFiles=new Set(refineOrder.filter(id=>selectedFiles.has(id)));
    renderTree();$("fileList").children[next]?.querySelector(".rowName").focus();
}
function renderTree(){
    const byId=new Map(db.patterns.map(p=>[p.id,p]));
    refineOrder=refineOrder.filter(id=>byId.has(id)).concat(db.patterns.map(p=>p.id).filter(id=>!refineOrder.includes(id)));
    const sig=JSON.stringify([db.patterns.map(p=>[p.id,p.size]),db.phases.map(p=>p.name),refineOrder,[...refineAliases],[...selectedFiles],[...selectedPhases],fileId,record?.id,db.history.map(r=>[r.id,r.rwp])]);
    if(sig===treeSignature)return;treeSignature=sig;
    $("nFiles").textContent=db.patterns.length;$("nPhases").textContent=selectedPhases.size;$("nResults").textContent=db.history.length;
    const rows=refineOrder.map((id,index)=>{
        const p=byId.get(id);
        const current=record?p.name===record.sample:p.id===fileId;
        const row=el("div","treeRow"+(current?" chosen":""));
        const check=el("input");check.type="checkbox";check.checked=selectedFiles.has(p.id);check.setAttribute("aria-label","加入本批次 "+p.name);
        check.onchange=()=>{if(check.checked)selectedFiles.add(p.id);else selectedFiles.delete(p.id);controls();};
        const name=btn(refineName(p),()=>openPattern(p),"rowName");
        name.title=refineAliases.has(p.id)?refineName(p)+" · "+p.name:p.name;
        if(current)name.setAttribute("aria-current","true");
        const actions=el("span","rowActions");
        for(const [label,title,action,disabled] of [
            ["✎","改名",()=>renamePattern(p),false],["↑","上移",()=>movePattern(index,-1),index===0],
            ["↓","下移",()=>movePattern(index,1),index===refineOrder.length-1],["×","删除工作区副本",()=>removePattern(p),false]
        ]){
            const b=btn(label,action);b.title=title+" · "+p.name;b.setAttribute("aria-label",b.title);b.disabled=disabled;actions.append(b);
        }
        row.append(check,name,actions);return row;
    });
    $("fileList").replaceChildren(...(rows.length?rows:[el("p","quiet","尚未导入谱图")]));
    const phases=[...selectedPhases].map((id,i)=>{
        const row=btn("",()=>chooseTab("setup"),"treeEntry","cube");
        row.append(el("span","",phaseName(id).replace(/\.cif$/i,"")));row.title=(i===0&&mode==="layered"?"织构主相 · ":"")+id;return row;
    });
    $("phaseTree").replaceChildren(...(phases.length?phases:[el("p","quiet","尚未选择物相")]));
    const recent=db.history.slice(0,5).map(r=>{
        const b=btn("",()=>openResult(r),"treeEntry"+(record?.id===r.id?" chosen":""),"chart");
        b.append(el("span","",r.sample));b.title=r.sample+" · "+timestamp(r.id)+" · Rwp "+num(r.rwp)+"%";return b;
    });
    $("historyTree").replaceChildren(...(recent.length?recent:[el("p","quiet","暂无精修记录")]));
}
let pendingSettings = Promise.resolve();
let demoPattern = null;
function remember(changes) {
    if (demoPattern) return;
    pendingSettings = pendingSettings.then(() => api("/api/settings", changes)).catch(notify);
}
function phaseName(id) { return db.phases.find(p => p.id === id)?.name || "待选择"; }
function updatePhases(ids) {
    selectedPhases = new Set(ids);
    remember({selected_ids: [...selectedPhases]});
    syncPhases(); renderTree(); controls();
}
function libraryActions(row) {
    const actions = el("span", "libraryActions");
    const rename = btn("改名", () => {
        const field = el("input", "aliasField");
        field.value = row.name; field.maxLength = 190; field.setAttribute("aria-label", "显示名");
        showDialog("修改显示名", field, [btn("保存", async () => {
            await api("/api/library/rename", {id: row.id, name: field.value.trim()});
            $("dialog").close(); await refresh();
        }, "primary")]);
        field.focus(); field.select();
    }, "linkbtn");
    actions.append(rename, btn("删除", () => confirmDo("移除库文件", "删除个人库中的「"+row.name+"」及其副本？", "删除", async () => {
        await pendingSettings;
        await api("/api/library/delete", {id: row.id});
        await refresh();
    }), "linkbtn"));
    if (!row.available) actions.prepend(btn("重新定位", () => relocate(row.id, row.original_name), "linkbtn"));
    return actions;
}
function relocate(id, name) {
    const picker = $("relocate");
    picker.accept = "."+name.split(".").pop();
    picker.value = "";
    picker.onchange = async () => {
        const f = picker.files[0];
        if (!f) return;
        try {
            await api("/api/upload", f, {"X-Filename": encodeURIComponent(f.name), "X-Relocate-Id": encodeURIComponent(id)});
            await refresh();
        } catch (error) { notify(error); }
    };
    picker.click();
}
function syncPhases(){
    const order = [...selectedPhases];
    const rows = [...order.map(id => db.phases.find(p => p.id === id)).filter(Boolean),
                  ...db.phases.filter(p => !selectedPhases.has(p.id))];
    $("phaseList").replaceChildren(...rows.map(p => {
        const index = order.indexOf(p.id), row = el("div","phaseCard");
        const toggle = btn(p.name + (p.available ? "" : " · 失联或校验失败"), () => {
            updatePhases(index < 0 ? [...order, p.id] : order.filter(id => id !== p.id));
        }, "phase");
        toggle.title = p.original_name;
        toggle.disabled = !p.available && index < 0;
        toggle.setAttribute("aria-pressed", String(index >= 0));
        row.append(toggle);
        if (index === 0 && mode === "layered") row.append(el("strong","primaryTag","织构主相"));
        if (index >= 0) {
            for (const [label, delta] of [["↑", -1], ["↓", 1]]) {
                const to = index + delta;
                const move = btn(label, () => {
                    const next = [...order];
                    [next[to], next[index]] = [next[index], next[to]];
                    updatePhases(next);
                }, "linkbtn");
                move.disabled = to < 0 || to >= order.length;
                move.setAttribute("aria-label", (delta < 0 ? "上移 " : "下移 ") + p.name);
                row.append(move);
            }
        }
        row.append(libraryActions(p));
        return row;
    }));
    if (!rows.length) $("phaseList").append(el("p","quiet","个人库为空，请添加 CIF。"));
}
async function refresh(){
    const seq=++stateSequence;
    const next=await api("/api/state"),first=!db.token;
    if(seq!==stateSequence)return;
    if(demoPattern){
        next.patterns=[demoPattern]; next.phases=[]; next.instruments=[]; next.history=[];
        next.settings={recent:[], selected_ids:[], last_params:{}, preferences:{}};
    }
    const phasesChanged=first||JSON.stringify(db.phases)!==JSON.stringify(next.phases);
    const instChanged=first||JSON.stringify(db.instruments)!==JSON.stringify(next.instruments);
    db=next;
    const params=db.settings.last_params;
    const missing=db.settings.recent.filter(id=>!db.patterns.some(p=>p.id===id));
    $("missingRecent").replaceChildren(...missing.map(id=>btn("失联 · "+id.split("/").pop()+" · 重新定位",()=>relocate(id,id),"linkbtn")));
    if(first){
        selectedPhases=new Set(db.settings.selected_ids);
        mode=params.mode||"powder";
        $("radiation").value=params.radiation||"";
        const recent=db.settings.recent.find(id=>db.patterns.some(p=>p.id===id));
        if(recent)selectedFiles.add(recent);
    }
    selectedFiles=new Set([...selectedFiles].filter(id=>db.patterns.some(p=>p.id===id)));
    selectedPhases=new Set([...selectedPhases].filter(id=>db.phases.some(p=>p.id===id)));
    if(instChanged){
        const s=$("instrument"),previous=s.value;
        s.replaceChildren(new Option("内置 Cu Kα",""),...db.instruments.map(v=>new Option(selectText(v.name)+(v.available?"":" · 失联或校验失败"),v.id)));
        s.value=first?(params.instrument||""):previous;
        if(s.selectedIndex<0)s.value="";
        $("instLibrary").replaceChildren(...db.instruments.map(row=>{
            const line=el("div","phaseCard");line.append(el("span","",row.name+(row.available?"":" · 失联或校验失败")),libraryActions(row));return line;
        }));
    }
    if(phasesChanged)syncPhases();
    syncTime=Date.now();renderTree();online(true);
    window.AprQuickAnalysis?.sync?.(db);
    if(!initialModeSet){
        initialModeSet=true;
        if(db.environment?.available===false)await switchWorkspace("quick");
        else if(selectedFiles.size)await openPattern(db.patterns.find(p=>selectedFiles.has(p.id)),false);
    }
}
let yScale="linear",dragTool="zoom",wave=null,hovered=null,waveRequest=0;
const countsFormat=new Intl.NumberFormat("en-US",{maximumFractionDigits:2});
function readPoint(point){
    hovered=point;
    const angle=point?.x,lambda=wave?.angstrom;
    const d=Number.isFinite(lambda)&&lambda>0&&angle>0&&angle<=180?
        lambda/(2*Math.sin(angle*Math.PI/360)):null;
    $("cursorAngle").textContent=num(angle,3);
    $("cursorD").textContent=num(d,4);
    for(const [id,value] of [["cursorObs",point?.observed],["cursorCalc",point?.calculated],["cursorDiff",point?.difference]]){
        $(id).textContent=Number.isFinite(value)?countsFormat.format(value):"—";
    }
}
function setWavelength(value){
    wave=value;
    const line=wave?.line==="Ka1"?"Kα₁ · ":"";
    $("dReadout").title=Number.isFinite(wave?.angstrom)?
        line+"λ = "+wave.angstrom+" Å · "+wave.source:"当前数据无可用的恒波长";
    readPoint(hovered);
}
function wavelengthQuery(){return new URLSearchParams({instrument:$("instrument").value,radiation:$("radiation").value});}
async function refreshPreviewWave(){
    if(record||!fileId)return;
    const seq=++waveRequest,id=fileId;
    setWavelength(null);
    try{
        const value=await api("/api/wavelength?"+wavelengthQuery());
        if(seq===waveRequest&&fileId===id&&!record)setWavelength(value);
    }catch(e){if(seq===waveRequest&&fileId===id&&!record)$("dReadout").title=e.message;}
}
const chart=new AprChart($("spectrum"),{onHover:readPoint});
function setChartOption(button){
    if(button.dataset.scale){yScale=button.dataset.scale;chart.setScale(yScale);}
    if(button.dataset.tool){dragTool=button.dataset.tool;chart.setTool(dragTool);}
    for(const b of document.querySelectorAll("[data-scale],[data-tool]")){
        b.setAttribute("aria-pressed",String(b.dataset.scale===yScale||b.dataset.tool===dragTool));
    }
}
function layerAvailable(key){return !!dataset&&(key==="observed"?!!dataset.x?.length:!!dataset[key]?.length);}
function renderLayers(){
    const list=[],legend=[];
    for(const [key,label] of Object.entries(series)){
        const available=layerAvailable(key),b=btn("",()=>{
            shown[key]=!shown[key];chart.setLayer(key,shown[key]);renderLayers();
        },"layerRow "+key);
        b.disabled=!available;b.setAttribute("aria-pressed",String(shown[key]&&available));b.title=(shown[key]?"隐藏":"显示")+label;
        b.append(el("span","swatch"),el("span","",label),icon(shown[key]&&available?"eye":"off"));list.push(b);
        if(shown[key]&&available){const leg=el("span","leg "+key);leg.append(el("i","swatch"),document.createTextNode(label));legend.push(leg);}
    }
    $("layers").replaceChildren(...list);
    $("legend").replaceChildren(...(legend.length?legend:[el("span","noLegend",dataset?"图层已隐藏":"强度 / 衍射角 2θ")]));
    for(const b of document.querySelectorAll("#zoomFit,[data-scale],[data-tool]"))b.disabled=!dataset?.x?.length;

}
function paintData(data,wavelength=null){
    dataset=data;
    chart.setData(data?{...data,name:record?.sample||data.name}:null);
    readPoint(null);setWavelength(wavelength);
    for(const [key,on] of Object.entries(shown))chart.setLayer(key,on);
    renderLayers();
    if(!$("exportMenu").hidden)exportMenu(true);
    $("infoFile").textContent=record?.sample||db.patterns.find(p=>p.id===fileId)?.name||"—";
    $("infoRange").textContent=data?.x?.length?num(Math.min(data.x[0],data.x.at(-1)),2)+" – "+num(Math.max(data.x[0],data.x.at(-1)),2)+"°":"—";
    $("infoPoints").textContent=Number.isFinite(data?.points)?data.points.toLocaleString("zh-CN"):"—";
    $("infoPoints").title=data?.points>data?.display_points?"全谱通道数。预览按角度顺序分段保留极值，导出保留完整谱线。":"全谱通道数";
}
function placeholderMessage(title,description){
    $("welcome").hidden=false;$("welcome").querySelector("h3").textContent=title;
    $("welcome").querySelector("p").textContent=description;
}
function resetView(){
    viewSequence++;traceSequence++;fileId=null;record=null;inputIssue=null;errorDetails="";steps=[];paintData(null);
    $("plotName").textContent="等待导入谱图";$("plotName").title="";
    placeholderMessage("打开一份实验谱图","导入谱图，添加 CIF，再选择与实验匹配的仪器参数。");
    renderAnalysis();renderTree();
}
async function loadSeries(path,id,title,tooltip=title){
    const seq=++viewSequence,isPattern=path==="/api/pattern";
    const query=isPattern?wavelengthQuery():new URLSearchParams();
    const originalWave=query.toString();query.set("id",id);
    $("plotName").textContent=title;$("plotName").title=tooltip;
    paintData(null);$("welcome").hidden=true;
    try{
        const result=await api(path+"?"+query);if(seq!==viewSequence)return;
        const selectionChanged=isPattern&&originalWave!==wavelengthQuery().toString();
        paintData(result,selectionChanged?null:result.wavelength);$("welcome").hidden=!!result.x?.length;
        if(selectionChanged)refreshPreviewWave();
        if(!result.x?.length)placeholderMessage("缺少可绘制的谱点","请核对原始谱图或打开完整报告。");
    }catch(e){
        if(seq!==viewSequence)return;
        placeholderMessage("谱图预览不可用",e.message);
        if(isPattern)showInputIssue(e,title);
    }
}
async function openPattern(p,rememberPath=true){
    if(rememberPath)api("/api/recent",{id:p.id}).catch(notify);
    autoJob="";record=null;fileId=p.id;steps=[];inputIssue=null;errorDetails="";traceSequence++;chooseTab("setup");
    renderTree();renderAnalysis();await loadSeries("/api/pattern",p.id,refineName(p),refineAliases.has(p.id)?refineName(p)+" · "+p.name:p.name);
}
async function openResult(r){
    autoJob="";record=r;fileId=null;steps=[];inputIssue=null;errorDetails="";const seq=++traceSequence;
    chooseTab("outcome");renderTree();renderAnalysis();
    const drawing=loadSeries("/api/profile",r.id,r.sample);
    try{const res=await api("/api/decisions?id="+encodeURIComponent(r.id));if(seq===traceSequence)steps=res.steps||[];}
    catch(e){if(seq===traceSequence)errorDetails=e.message;}
    if(seq===traceSequence)renderTrace();
    await drawing;
}
function badge(label,cls,tip){const e=el("span","badge "+cls,label);if(tip)e.title=tip;return e;}
function linkBtn(label,url,sym,cls="",download){
    const a=el("a","btn "+cls);a.href=url;
    if(download)a.download=download;else{a.target="_blank";a.rel="noopener";}
    a.append(icon(sym),document.createTextNode(label));return a;
}
const axes=["a","b","c","α","β","γ","V"];
const units=["Å","Å","Å","°","°","°","Å³"];
function previewReport(r){
    const frame=el("iframe");frame.title=r.sample+" · 精修体检报告";frame.setAttribute("sandbox","");frame.src=r.report;
    showDialog(r.sample+" · 体检报告",frame,[linkBtn("单独打开",r.report,"external")]);
    $("dialog").classList.add("reportDialog");
}
function appendCellValue(table,name,value,esd,unit){
    const row=el("tr"),heading=el("th","",name);
    heading.scope="row";
    row.append(heading,el("td","",num(value,5)),el("td","",num(esd,5)),el("td","",unit));table.append(row);
}
function problemCard(title,advice,detail="",level="red"){
    const card=el("section","diagnosis "+level);
    card.append(el("h3","",title),el("p","",advice));
    if(detail){
        const fold=el("details");fold.append(el("summary","","查看依据"),el("pre","",detail));card.append(fold);
    }
    return card;
}
function errorCard(detail,context="",kind="job"){
    const prefix=context?context+" · ":"";
    if(/连接不到|未连接|Failed to fetch|环境自检|GSAS-II 环境|精修需要 GSAS-II|ModuleNotFoundError|ImportError|DLL load failed|No module named/i.test(detail)){
        const card=problemCard(prefix+"环境问题","点「环境与依赖状态」检查连接和 GSAS-II 配置，再重试。",detail);
        card.append(btn("环境与依赖状态",showEnvironment,"linkbtn"));return card;
    }
    if(/CIF.*(格式|不完整|无法)|无法.*CIF/i.test(detail))
        return problemCard(prefix+"数据格式问题","检查 CIF 的晶胞、空间群和原子位点，再重新导入物相。",detail);
    if(/无法解析|文件类型|文件格式|格式错误|两列|三列|标准差|递增|通道|无法读取谱图|RAW.*(版本|扫描|文件|数据头)/i.test(detail)){
        const card=problemCard(prefix+"数据格式问题","文本谱图需至少 20 行，前两列为严格递增的 2θ（°）和计数。若有负计数，请提供第三列正标准差。RAW 可从仪器软件导出为单条 XY 扫描。",detail);
        card.append(btn("下载标准双列谱图模板 (.xy)",downloadTemplate,"linkbtn"));return card;
    }
    if(/未收敛|不收敛|未能收敛|奇异|秩亏|singular|not converg|failed to converge/i.test(detail))
        return problemCard(prefix+"精修未收敛","核对物相 CIF、仪器波长和峰位。层状样品请确认织构主相，再重新精修。",detail);
    return kind==="input"?problemCard(prefix+"谱图读取失败","核对文件是否完整，展开依据查看读取提示。",detail):
        problemCard(prefix+"精修未完成","展开运行日志或样品体检报告查看失败步骤，核对该样品的输入和仪器配置后重试。",detail);
}
function showInputIssue(error,name,kind="input"){
    inputIssue=errorCard(error.message||String(error),name,kind);renderAnalysis();chooseTab("outcome");
}
function qualityCard(r){
    if(!r.gpx&&!Number.isFinite(r.rwp)&&r.reason)return errorCard(r.reason,r.sample);
    const concerns=[],details=[];
    let level="yellow";
    if(["红灯","黄灯"].includes(r.a)){
        concerns.push("拟合"+r.a+"。核对差值曲线中的峰位、峰宽和漏峰，再查看体检报告及决策记录。");
        details.push(...(r.fit_reasons||[]));if(r.a==="红灯")level="red";
    }
    if(r.phase_count>1&&["红灯","黄灯"].includes(r.b)){
        concerns.push("定量"+r.b+"。报告质量分数前，核对各相粒径、吸收差异和微吸收修正的适用性。");
        details.push(r.quant_reason);if(r.b==="红灯")level="red";
    }
    return concerns.length?problemCard("质量复核建议",concerns.join(" "),details.filter(Boolean).join("\n"),level):null;
}
function renderAnalysis(){
    const box=$("outcome");box.replaceChildren();$("resultFiles").replaceChildren();
    if(inputIssue)box.append(inputIssue);
    if(!record){if(!inputIssue)box.append(el("p","emptySmall","精修完成后，可在这里查看拟合指标和晶胞参数。"));renderTrace();return;}
    const r=record,bar=el("div","badges");
    const review=qualityCard(r);if(review)box.append(review);
    bar.append(badge(fitText[r.a]||"待核查",colors[r.a]||"neutral",r.reason||r.fit_reasons?.join("；")));
    if(r.phase_count>1)bar.append(badge(quantText[r.b]||"定量待核查",colors[r.b]||"neutral",r.quant_reason));
    if(modeText[r.mode])bar.append(badge(modeText[r.mode],"neutral"));
    const metrics=el("div","metrics");
    for(const [label,val,unit] of [["Rwp",r.rwp,"%"],["Le Bail",r.lebail,"%"],["GOF",r.gof,""]]){
        const m=el("div","metric"),v=el("strong","",num(val));if(unit&&Number.isFinite(val))v.append(el("em","",unit));m.append(el("small","",label),v);metrics.append(m);
    }
    box.append(bar,metrics);
    if(r.reason&&!review)box.append(el("p","hint",r.reason));
    if(Object.keys(r.physical||{}).length)box.append(el("h3","","晶胞参数"));
    const details=el("details","fold");details.append(el("summary","","完整参数与标准不确定度"));
    for(const [phase,p] of Object.entries(r.physical||{})){
        const part=el("div","phaseResult"),summary=el("div","cellSummary");
        part.append(el("strong","",phase),summary);
        for(const i of p.axes||[]){
            const pair=el("span","cellPair");
            pair.append(el("small","",axes[i]),el("b","",num(p.final?.[i],4)),el("small","",units[i]));summary.append(pair);
        }
        if(r.phase_count>1){
            const pair=el("span","cellPair");pair.append(el("b","",num(p.wt_pct,2)),el("small","","wt%"));summary.append(pair);
        }
        if(!summary.childElementCount)summary.textContent="见完整参数";
        box.append(part);
        const table=el("table","cellTable");table.append(el("caption","",phase));
        const heads=el("tr");for(const title of ["参数","终值","± esd","单位"])heads.append(el("th","",title));
        table.createTHead().append(heads);
        const body=table.createTBody();
        axes.forEach((a,i)=>appendCellValue(body,a,p.final?.[i],p.esd?.[i],units[i]));
        if(r.phase_count>1)appendCellValue(body,"质量分数",p.wt_pct,p.wt_esd,"wt%");
        details.append(table);
    }
    if(Object.keys(r.physical||{}).length)box.append(details);
    const row=el("dl","detailgrid");
    row.append(el("dt","","Rexp"),el("dd","",Number.isFinite(r.rexp)?num(r.rexp)+"%":"—"),el("dt","","精修耗时"),el("dd","",Number.isFinite(r.seconds)?clock(r.seconds):"—"));
    box.append(row);
    const actions=el("div","actions"),prefix="/results/"+encodeURIComponent(r.id)+"/";
    if(r.report)actions.append(btn("体检报告",()=>previewReport(r),"btn emph","book"));
    const files=$("resultFiles");
    if(r.gpx)files.append(linkBtn("GPX 工程",r.gpx,"download","","final.gpx"));
    if(r.plot)files.append(linkBtn("谱线 CSV",prefix+"origin_profile.csv","download","","origin_profile.csv"),
        linkBtn("反射 HKL",prefix+"origin_hkl.csv","download","","origin_hkl.csv"));
    box.append(actions);
    renderTrace();
}
function renderTrace(){
    const box=$("trace");box.replaceChildren();
    if(!record||!steps.length){box.append(el("p","emptySmall",errorDetails||(!record?"选择精修结果后，可查看各步的采用与回退原因。":"暂无决策条目")));return;}
    const top=el("div","sectiontop");top.append(el("h3","","决策轨迹 · "+steps.length));
    const label=el("label"),check=el("input");check.type="checkbox";check.checked=traceFilter;
    check.onchange=()=>{traceFilter=check.checked;renderTrace();};label.append(check,document.createTextNode("仅看拒绝 / 回退"));top.append(label);box.append(top);
    const statusText={accepted:["采用","green"],rejected:["拒绝","yellow"],rollback:["回退","red"],baseline:["对照","blue"]};
    const visible=steps.filter(s=>!traceFilter||["rejected","rollback"].includes(s.status));
    if(!visible.length)box.append(el("p","emptySmall","没有拒绝或回退的步骤。"));
    for(const s of visible){
        const line=el("div","traceRow"),head=el("div","traceTop"),state=statusText[s.status]||[s.status||"记录","neutral"];
        head.append(el("strong","","#"+s.step_id+"　"+(s.candidate_name||s.stage||"")),badge(...state));
        line.append(head);if(s.reason_cn)line.append(el("p","",s.reason_cn));
        if(Number.isFinite(s.Rwp))line.append(el("p","","Rwp "+num(s.Rwp)+"%"+(s.rank_vs_vars?"　秩 / 参数 "+s.rank_vs_vars:"")));
        box.append(line);
    }
}

function drawJob(){
    const active=busy(),states={idle:"待运行",running:"精修中",queued:"排队中",stopping:"正在中止",completed:"已完成",failed:"异常",cancelled:"已中止"};
    const viewed=record&&!active&&(job.state==="idle"||job.state==="completed");
    const state=viewed?(record.gpx?"completed":record.a==="红灯"?"failed":"archived"):job.state;
    const word=state==="archived"?"历史结果":states[state]||"待运行";
    $("runState").className="badge "+(active?"blue":state==="failed"?"red":state==="completed"?"green":"neutral");
    $("runState").textContent=word;
    if(workMode==="refine"){
        $("footerState").textContent=active?(job.sample||"")+" · "+word:word;
        $("footerRight").textContent=job.id?(job.total||1)+" 份谱图 · "+clock(job.elapsed):"AprXRD";
    }
    const showDetails=active||["failed","cancelled"].includes(job.state)||
        job.state==="completed"&&!!job.logs&&record?.id===job.results?.at(-1)?.id;
    $("jobInfo").hidden=!showDetails;
    [...$("steps").children].forEach((li,i)=>{
        li.className=state==="completed"||active&&i<job.stage?"done":active&&i===job.stage?"live":"";
    });
    if(showDetails){
        $("jobName").textContent=job.sample||"准备工作区";$("timer").textContent=clock(job.elapsed);
        $("progress").value=job.progress_pct||0;
        $("runMeta").textContent=active?"第 "+Math.max(job.index||0,1)+" / "+(job.total||1)+" 份 · 预计 "+(job.progress_pct||0)+"%":job.message||word;
        $("cancelBtn").hidden=!active;$("cancelBtn").disabled=job.state==="stopping";
        const log=$("logText"),end=log.scrollTop+log.clientHeight>=log.scrollHeight-8;
        if(log.textContent!==(job.logs||"")){log.textContent=job.logs||"";if(end)log.scrollTop=log.scrollHeight;}
    }
    controls();
}
async function poll(){
    if(ended)return;
    try{
        if(!db.token)await refresh();
        const newJob=await api("/api/status");
        if(ended)return;
        const firstJob=!observedJob&&newJob.id;
        if(firstJob||newJob.id&&observedJob!==newJob.id){
            observedJob=newJob.id;$("logs").open=false;
            if(!record&&!fileId||["running","queued"].includes(newJob.state))autoJob=newJob.id;
        }
        job=newJob;drawJob();
        const mark=[job.id,job.state,(job.results||[]).length].join("|");
        if(mark!==lastJobKey||!isOnline||(!editing&&Date.now()-syncTime>12000)){
            lastJobKey=mark;await refresh();
        }
        if(autoJob&&job.id===autoJob&&!busy()){
            autoJob="";
            const failed=job.state==="failed"&&job.results?.find(r=>!r.gpx);
            const result=failed||job.results?.at(-1);
            if(result)await openResult(result);
            if(job.state==="failed"&&(!failed||!failed.reason&&!Number.isFinite(failed.rwp)))
                showInputIssue(Error(job.message+"\n"+(job.logs||"")),"本批精修","job");
        }
    }catch(e){if(!ended){online(false);$("footerState").textContent=e.message;}}
    if(!ended)setTimeout(poll,busy()?600:1250);
}
async function importFiles(files,cifOnly=false){
    if(!files.length||!isOnline||ended)return;
    editing++;controls();let lastPattern=null,numAdded=0;
    let importing="";
    try{
        for(const f of files){
            importing=f.name;
            const phase=/\.cif$/i.test(f.name);
            if(cifOnly&&!phase||!phase&&!/\.(raw|xy|xye|txt|dat)$/i.test(f.name))throw Error("文件类型不受支持 · "+f.name);
            const uploaded=await api("/api/upload",f,{"X-Filename":encodeURIComponent(f.name)});
            if(phase)selectedPhases.add(uploaded.id);else{selectedFiles.add(uploaded.id);lastPattern=uploaded;}
            numAdded++;
        }
    }catch(error){
        error.importName=importing;throw error;
    }finally{
        editing--;await refresh();syncPhases();renderTree();controls();
        if(numAdded)remember({selected_ids:[...selectedPhases]});
        if(lastPattern)await openPattern(lastPattern);else if(numAdded)chooseTab("setup");
    }
    notify("已导入 "+numAdded+" 个文件");
}
async function example(){
    if(editing||!isOnline)return;
    editing++;controls();
    try{
        await pendingSettings;
        const session=await api("/api/example",{});
        demoPattern=session.pattern;
        await refresh();
        await switchWorkspace("quick");
        await window.AprQuickAnalysis.showExample(demoPattern.id);
    }finally{editing--;controls();}
}
async function start(){
    if($("runBtn").disabled)return;posting=true;controls();
    try{
        const paths=[...selectedFiles];
        if(record||fileId!==paths[0])openPattern(db.patterns.find(p=>p.id===paths[0])).catch(notify);
        const submitted=await api("/api/run",{patterns:paths,phases:[...selectedPhases],mode,instrument:$("instrument").value,radiation:$("radiation").value});
        observedJob=submitted.id;autoJob=submitted.id;$("logs").open=false;
        job=await api("/api/status");drawJob();chooseTab("setup");
    }catch(error){showInputIssue(error,"提交批次","job");}finally{posting=false;controls();}
}
async function history(){
    await refresh();const list=el("div");
    if(!db.history.length)list.append(el("p","emptySmall","工作区还没有精修结果。"));
    for(const r of db.history){
        const b=btn("",()=>{$("dialog").close();return openResult(r);},"histRow","chart");
        const name=el("span","histName",r.sample);name.append(el("small","",timestamp(r.id)+" · "+(modeText[r.mode]||"模式未记录")));
        b.append(name,el("strong","","Rwp "+num(r.rwp)+(Number.isFinite(r.rwp)?"%":"")),badge(fitText[r.a]||"待复核",colors[r.a]||"neutral"));list.append(b);
    }
    showDialog("精修历史",list);
}
function menu(open){
    $("menu").hidden=!open;$("menuBtn").setAttribute("aria-expanded",String(open));
}
function downloadTemplate(){
    const counts=[12,11,13,12,15,17,23,32,48,70,94,108,93,71,49,33,24,18,15,13,12,13,11,12,12];
    const rows=counts.map((count,i)=>(20+i*.02).toFixed(2)+" "+count);
    const url=URL.createObjectURL(new Blob([rows.join("\r\n")+"\r\n"],{type:"text/plain"}));
    const link=el("a");link.href=url;link.download="AprXRD_标准双列模板.xy";link.click();
    setTimeout(()=>URL.revokeObjectURL(url),15000);
}
function exportMenu(open){
    $("exportMenu").hidden=!open;$("exportBtn").setAttribute("aria-expanded",String(open));
    if(!open)return;
    const quick=workMode==="quick",active=quick?window.AprQuickAnalysis.exportState():null;
    const image=quick?active.image:!!dataset?.x.length;
    $("exportPng").disabled=$("exportSvg").disabled=!image;
    $("copyCurve").disabled=quick?!active.sample:!image;
    $("copyCurve").title=quick?(active.sample||"请选择正在显示的样品"):"复制当前谱图的完整角度范围和通道";
    $("tableExports").hidden=!quick;
    $("resultFiles").hidden=quick;
    $("openResultDir").hidden=quick;
    $("openResultDir").disabled=quick||!record||!isOnline;
    $("openResultDir").title=$("openResultDir").disabled?"请先在精修工作区打开本次结果":"打开 "+record.id;
}
function exportCurrentView(format){
    if(workMode==="quick")return window.AprQuickAnalysis.exportImage(format);
    if(dataset?.x.length)return chart.exportView(format);
}
function spectrumTsv(data){
    const columns=[["2theta(deg)",data.x],["I_obs",data.observed]];
    for(const [label,values] of [["I_corrected",data.corrected],["I_calc",data.calculated],["Diff",data.difference]]){
        if(values?.length)columns.push([label,values]);
    }
    const lines=[columns.map(([label])=>label).join("\t")];
    for(let i=0;i<data.x.length;i++)lines.push(columns.map(([,values])=>values[i]??"").join("\t"));
    return lines.join("\r\n");
}
async function copyCurve(){
    let data=dataset;
    if(workMode==="quick")data=await window.AprQuickAnalysis.exportCurve();
    else if(data&&data.points>data.x.length){
        const full=await api("/api/analysis/pattern",{id:fileId});
        let previewIndex=0;
        for(let i=0;i<full.x.length&&previewIndex<data.x.length;i++){
            if(full.x[i]===data.x[previewIndex]&&full.y[i]===data.observed[previewIndex])previewIndex++;
        }
        if(full.x.length!==data.points||previewIndex!==data.x.length)
            throw Error("完整通道与当前预览不一致，请核对谱图并重新打开后复制。");
        data={x:full.x,observed:full.y};
    }
    if(!data?.x.length)throw Error("请先选择已载入的谱图。");
    const tsv=spectrumTsv(data);
    try{await navigator.clipboard.writeText(tsv);}
    catch{
        const field=el("textarea","copyField");field.readOnly=true;field.value=tsv;
        field.setAttribute("aria-label","当前谱图 TSV 数据");
        showDialog("复制谱线数据",field);field.focus();field.select();
        if(!document.execCommand("copy")){notify("请按 Ctrl+C 复制已选中的谱线数据。");return;}
        $("dialog").close();
    }
    notify("已复制 "+data.x.length+" 个谱点，可直接粘贴到 Origin。");
}
function guide(){
    const ol=el("ol");
    for(const line of ["打开谱图或拖入文件。左边勾选框决定本次批次，点文件名预览实测谱。",
        "在右栏选择物相与样品模式。层状强织构模式下，可用上下箭头将织构主相移到首位，核对批次摘要后运行。",
        "选择与实验匹配的仪器参数，点顶栏“开始精修”。进度和运行日志可在右上查看。",
        "拖框检查局部峰形，按 Shift 拖动平移，双击恢复全谱。在「显示」中切换 √I 或 Log 查看弱峰，差值和光标强度始终使用原始计数。",
        "顶栏「导出」可保存当前视野图片、复制谱线到 Origin，或打开正在查看的精修结果目录。"])
        ol.append(el("li","",line));
    showDialog("AprXRD 使用指南",ol);
}
function setupSplitter(id,side,min,max){
    const s=$(id),panel=document.querySelector(side==="left"?".explorer":".inspector");
    function size(delta){
        if(matchMedia("(max-width:940px)").matches||side==="left"&&$("workspace").classList.contains("noLeft"))return;
        const other=document.querySelector(side==="left"?".inspector":".explorer").clientWidth;
        const limit=Math.min(max,$("workspace").clientWidth-other-310);
        const v=Math.max(min,Math.min(limit,panel.getBoundingClientRect().width+delta));
        $("workspace").style.setProperty("--"+side,v+"px");s.setAttribute("aria-valuenow",String(Math.round(v)));
    }
    let last=null;
    s.addEventListener("pointerdown",e=>{last=e.clientX;s.setPointerCapture(e.pointerId);e.preventDefault();});
    s.addEventListener("pointermove",e=>{if(last===null)return;size((e.clientX-last)*(side==="left"?1:-1));last=e.clientX;});
    s.addEventListener("lostpointercapture",()=>last=null);
    s.addEventListener("keydown",e=>{if(["ArrowLeft","ArrowRight"].includes(e.key)){e.preventDefault();size((e.key==="ArrowLeft"?-16:16)*(side==="left"?1:-1));}});
    s.setAttribute("aria-valuemin",min);s.setAttribute("aria-valuemax",max);s.setAttribute("aria-valuenow",Math.round(panel.getBoundingClientRect().width));
}
async function switchWorkspace(next){
    const seq=++modeRequest;
    if(next==="quick"){
        if(!analysisReady){
            analysisReady=window.AprQuickAnalysis.mount($("quickWorkspace"),{
                api, refresh, notify, icon, downloadTemplate, errorCard, removePattern, remember, example,
                temporary:()=>!!demoPattern, manage:()=>switchWorkspace("refine"), state:()=>db, handoff:transferFromAnalysis,
                exportToken:()=>db.token, initial:()=>[...selectedFiles]
            }).catch(error=>{analysisReady=null;throw error;});
        }
        await analysisReady;if(seq!==modeRequest)return;
    }
    exportMenu(false);workMode=next;
    const quick=next==="quick";
    $("workspace").hidden=quick;$("quickWorkspace").hidden=!quick;
    $("modeQuick").setAttribute("aria-pressed",String(quick));$("modeRefine").setAttribute("aria-pressed",String(!quick));
    for(const id of ["sidebarBtn","runBtn","historyBtn"])$(id).hidden=quick;
    if(quick){$("footerState").textContent="谱图分析";$("footerRight").textContent="AprXRD";window.AprQuickAnalysis.activate(db);}
    else drawJob();
    if(!quick&&db.environment?.available===false)notify("全谱精修需要 GSAS-II，可运行工具包中的环境自检。");
}
async function transferFromAnalysis(patternId,phaseId){
    if(!isOnline||ended)throw Error("本地工作站未连接。");
    if(busy())throw Error("已有精修任务正在运行，请在本批次结束后转入。");
    const p=db.patterns.find(p=>p.id===patternId);
    if(!p||phaseId&&!db.phases.some(p=>p.id===phaseId))throw Error("文件已变动，请刷新样品列表。");
    selectedFiles=new Set([p.id]);selectedPhases=new Set(phaseId?[phaseId]:[]);
    remember({selected_ids:[...selectedPhases]});
    await switchWorkspace("refine");syncPhases();renderTree();controls();await openPattern(p);
}
on("modeQuick",()=>switchWorkspace("quick"));on("modeRefine",()=>switchWorkspace("refine"));
function openFiles(){if(demoPattern)return;if(workMode==="quick")$("qaFiles").click();else $("patterns").click();}
on("openBtn",openFiles);
on("addCif",()=>$("cifs").click());on("demoBtn",example);
on("menuExample",example);
on("exitExample",()=>location.reload());
on("addInst",()=>$("instFile").click());
$("instFile").onchange=async e=>{
    const f=e.target.files[0];e.target.value="";if(!f)return;
    try{
        const item=await api("/api/upload",f,{"X-Filename":encodeURIComponent(f.name)});
        await refresh();$("instrument").value=item.id;
        $("instrument").dispatchEvent(new Event("change"));
    }catch(error){notify(error);}
};
on("env",showEnvironment);
for(const id of ["welcomeTemplate","menuTemplate"])on(id,downloadTemplate);
on("exportBtn",()=>exportMenu($("exportMenu").hidden));
on("exportPng",()=>exportCurrentView("png"));on("exportSvg",()=>exportCurrentView("svg"));
on("copyCurve",copyCurve);on("openResultDir",()=>record&&api("/api/open_folder",{id:record.id}));
on("runBtn",start);on("historyBtn",history);on("guideBtn",guide);
on("zoomFit",()=>chart.reset());
for(const b of document.querySelectorAll("[data-scale],[data-tool]"))b.onclick=()=>setChartOption(b);
for(const id of ["instrument","radiation"])$(id).addEventListener("change",()=>{remember({last_params:{[id]:$(id).value}});controls();refreshPreviewWave();});
on("menuBtn",()=>menu($("menu").hidden));on("closeDialog",()=>$("dialog").close());
document.addEventListener("click",e=>{
    if(!$("displayMenu").contains(e.target))$("displayMenu").open=false;
    if(!$("menuBtn").contains(e.target))menu(false);
    if(!$("exportBtn").contains(e.target))exportMenu(false);
});
document.addEventListener("keydown",e=>{
    if(e.key==="Escape"){
        if($("displayMenu").open){$("displayMenu").open=false;$("displayMenu").querySelector("summary").focus();}
        if(!$("exportMenu").hidden)$("exportBtn").focus();
        if(!$("menu").hidden)$("menuBtn").focus();
        menu(false);exportMenu(false);
    }
    if(e.ctrlKey&&!e.altKey&&e.key.toLowerCase()==="o"&&!$("dialog").open&&isOnline){e.preventDefault();openFiles();}
});
on("sidebarBtn",()=>{
    const closed=$("workspace").classList.toggle("noLeft");
    $("sidebarBtn").setAttribute("aria-expanded",String(!closed));$("sidebarBtn").setAttribute("aria-label",closed?"展开工程栏":"折叠工程栏");
});
on("cancelBtn",()=>confirmDo("中止当前批次？","已完成样品可以在精修历史中查看。","中止任务",()=>api("/api/cancel",{id:job.id})));
on("shutdownBtn",()=>confirmDo("关闭 AprXRD？",busy()?"正在精修的任务将结束。":"下次双击 AprXRD 即可继续使用。","关闭工作站",async()=>{
    await pendingSettings;
    await api("/api/shutdown",{});ended=true;online(false);$("footerState").textContent="工作站已关闭";$("jobInfo").hidden=true;
}));
for(const inputId of ["patterns","cifs"])$(inputId).onchange=async e=>{
    const files=[...e.target.files];e.target.value="";
    try{await importFiles(files,inputId==="cifs");}catch(err){showInputIssue(err,err.importName||"导入文件");}
};
for(const b of $("modes").children)b.onclick=()=>{mode=b.dataset.mode;remember({last_params:{mode}});treeSignature="";syncPhases();renderTree();controls();};
for(const b of $("tabs").children)b.onclick=()=>chooseTab(b.dataset.panel);
$("tabs").onkeydown=e=>{
    const tabs=[...$("tabs").children],pos=tabs.indexOf(e.target);
    if(pos<0||!["ArrowLeft","ArrowRight","Home","End"].includes(e.key))return;
    e.preventDefault();
    const next=e.key==="Home"?0:e.key==="End"?tabs.length-1:(pos+(e.key==="ArrowLeft"?-1:1)+tabs.length)%tabs.length;
    chooseTab(tabs[next].dataset.panel,true);
};
const dragArea=$("workspace");
let dragCount=0;
function filesDrag(e){return Array.from(e.dataTransfer?.types||[]).includes("Files");}
dragArea.addEventListener("dragenter",e=>{if(filesDrag(e)){e.preventDefault();dragCount++;$("dropCue").hidden=false;}});
dragArea.addEventListener("dragover",e=>{if(filesDrag(e))e.preventDefault();});
dragArea.addEventListener("dragleave",e=>{if(filesDrag(e)&&--dragCount<=0){dragCount=0;$("dropCue").hidden=true;}});
window.addEventListener("drop",e=>{
    if(!filesDrag(e))return;
    if(demoPattern){e.preventDefault();notify("退出临时示例后可导入个人文件。");return;}
    if(workMode==="quick"){e.preventDefault();window.AprQuickAnalysis.importFiles([...e.dataTransfer.files]).catch(notify);return;}
    e.preventDefault();dragCount=0;$("dropCue").hidden=true;importFiles([...e.dataTransfer.files]).catch(err=>showInputIssue(err,err.importName||"导入文件"));
});
window.addEventListener("dragover",e=>{if(filesDrag(e))e.preventDefault();});
setupSplitter("splitLeft","left",160,425);setupSplitter("splitRight","right",280,680);
chooseTab("setup");resetView();controls();poll();
