/* Multi-scan viewer. Reuses the workstation's native Canvas/SVG painters and 300 dpi exporter. */
(() => {
    'use strict';
    const colors = ['#D99018','#2B7BBA','#D95B6A','#2F9B7A','#7C60B8','#C86432'];
    const finite = Number.isFinite;
    const clamp = (x,a,b) => Math.min(b,Math.max(a,x));
    const fmt = x => new Intl.NumberFormat('en-US',{maximumFractionDigits:3}).format(x);
    const noTrace = {x:[], y:[]};

    function lower(xs, target) {
        let lo=0, hi=xs.length;
        while (lo<hi) {
            const mid=Math.floor((lo+hi)/2);
            if(xs[mid]<target)lo=mid+1;else hi=mid;
        }
        return lo;
    }
    function pairs(x,y) {
        if(!x || !y || x.length!==y.length || !x.length)return noTrace;
        if(!x.some((v,i)=>!finite(v)||(i>0&&v<x[i-1])))return {x,y};
        const ids=Array.from(x.keys()).filter(i=>finite(x[i])).sort((i,j)=>x[i]-x[j]);
        return {x:ids.map(i=>x[i]),y:ids.map(i=>y[i])};
    }
    function extrema(trace,lo,hi) {
        const first=lower(trace.x,lo),end=lower(trace.x,hi)+1;
        let min=Infinity,max=-Infinity;
        for(let i=first;i<Math.min(end,trace.x.length)&&trace.x[i]<=hi;i++) {
            const y=trace.y[i];
            if(finite(y)){min=Math.min(min,y);max=Math.max(max,y);}
        }
        return {min,max};
    }
    function ticks(a,b,desired) {
        const raw=(b-a)/Math.max(1,desired);
        if(!finite(raw)||raw<=0)return [];
        const magnitude=10**Math.floor(Math.log10(raw)), q=raw/magnitude;
        const step=magnitude*(q<=1.5?1:q<=3?2:q<=7?5:10);
        const start=Math.ceil(a/step-1e-10)*step;
        const count=Math.min(75,Math.max(0,1+Math.floor((b-start)/step+1e-9)));
        return Array.from({length:count},(_,i)=>+(start+i*step).toPrecision(10));
    }
    function labelTicks(t) {
        if(Math.abs(t)>=1e6)return +(t/1e6).toPrecision(4)+'M';
        if(Math.abs(t)>=1e4)return +(t/1e3).toPrecision(4)+'k';
        return fmt(t);
    }

    class AprAnalysisPlot extends AprChart {
        constructor(canvas,options={}) {
            super(canvas,options);
            this.onPick=options.onPick;this.onPeakWindow=options.onPeakWindow;
            this.scans=[];this.references=[];this.mode='stacked';this.normalization='raw';
            this.gap=.65;this.roi=null;this.layers={peaks:true,references:true,fitted:true};
        }
        bindEvents() {
            super.bindEvents();
            let start=null;
            this.canvas.addEventListener('pointerdown',e=>{start=[e.clientX,e.clientY];});
            this.canvas.addEventListener('pointercancel',()=>{start=null;});
            this.canvas.addEventListener('pointerup',e=>{
                if(!start)return;
                const distance=Math.hypot(e.clientX-start[0],e.clientY-start[1]);start=null;
                if(distance>5||e.button!==0||this.tool==='pan')return;
                const r=this.canvas.getBoundingClientRect();
                this.pointAt({x:e.clientX-r.left,y:e.clientY-r.top});
                if(this.hover?.point)this.onPick?.(this.hover.point);
            });
        }
        setData(payload={}) {
            const oldKey=this.data?.key, old=[this.lo,this.hi];
            this.clearHover();this.finishDrag();
            this.scans=(payload.patterns||[]).map((s,i)=>{
                const t=pairs(s.x,s.observed||s.y);
                const rawFits=Array.isArray(s.fitted)?s.fitted:(s.fitted?[s.fitted]:[]);
                const fits=rawFits.map(f=>pairs(f.x,f.y)).filter(f=>f.x.length);
                return {id:s.id,name:s.name||String(s.id),color:s.color||colors[i%colors.length],
                    trace:t,fits,peaks:s.peaks||[],extent:extrema(t,-Infinity,Infinity)};
            }).filter(s=>s.trace.x.length);
            this.references=(payload.references||[]).map((r,i)=>{
                const sticks=(r.sticks||[]).filter(v=>finite(v.x)).slice().sort((a,b)=>a.x-b.x);
                const max=sticks.reduce((m,v)=>Math.max(m,finite(v.intensity)?v.intensity:0),0);
                return {id:r.id,name:r.name||String(r.id),sticks,max,color:r.color||['#2F9B7A','#7C60B8','#A25E39'][i%3]};
            });
            const limits=this.scans.map(s=>[s.trace.x[0],s.trace.x.at(-1)]);
            if(!limits.length)for(const r of this.references){
                if(r.sticks.length)limits.push([r.sticks[0].x,r.sticks.at(-1).x]);
            }
            if(!limits.length){this.data=null;this.layout=null;this.schedule();return;}
            const key=JSON.stringify(this.scans.map(s=>s.id));
            this.data={name:payload.name||'XRD 峰位与织构分析',key};
            const a=Math.min(...limits.map(v=>v[0])),b=Math.max(...limits.map(v=>v[1]));
            this.bounds=a<b?[a,b]:[a-.5,b+.5];
            if(oldKey===key && old.every(finite))this.setView(...old); else this.reset();
            this.updateCursor();
        }
        setMode(mode) {
            if(!['stacked','overlay'].includes(mode))return;
            this.mode=mode;this.yRange=null;this.clearHover();this.schedule();
        }
        setNormalize(value) {
            const mode=value===true?'global':value===false?'raw':value;
            if(!['raw','local','global'].includes(mode))return;
            this.normalization=mode;this.yRange=null;this.clearHover();this.schedule();
        }
        setStackGap(value) {
            if(!finite(+value))return;
            this.gap=clamp(+value,0,3);this.yRange=null;this.schedule();
        }
        setPeakWindow(lo,hi) {
            this.roi=finite(lo)&&finite(hi)&&hi>lo?[lo,hi]:null;
            this.schedule();
        }
        setRange(lo,hi) {this.yRange=null;this.setView(lo,hi);}
        getView() {return this.data?{lo:this.lo,hi:this.hi}:null;}
        fit() {this.reset();}
        setLayers(opts={}) {
            for(const key of ['peaks','references','fitted'])if(key in opts)this.layers[key]=!!opts[key];
            this.clearHover();this.schedule();
        }
        setTool(tool) {
            if(!['pan','pick','window','zoom'].includes(tool))return;
            this.tool=tool;this.finishDrag();
        }
        updateBrush(pos) {
            super.updateBrush(pos);
            if(this.tool==='window' || this.tool==='pick')this.drag.selectY=false;
        }
        setView(lo,hi) {
            if(this.drag&&!this.drag.pan&&this.tool==='window'){
                if(hi>lo){this.finishDrag();this.setPeakWindow(lo,hi);this.onPeakWindow?.({lo,hi});}
            }else if(!this.drag||this.drag.pan||this.tool!=='pick')super.setView(lo,hi);
        }
        palette() {return {...super.palette(),canvas:'#FFFFFF',surface:'#FFFFFF'};}
        layoutFor(w,h) {
            if(!this.data||w<125||h<110)return null;
            const refs=this.layers.references?this.references:[];
            const left=w<390?57:76, right=w-20, width=Math.max(1,right-left), bottom=h-44;
            const legend=[];let lx=left,ly=14;
            const labels=this.scans.map(s=>({name:s.name,color:s.color}));
            if(this.layers.fitted&&this.scans.some(s=>s.fits.length))labels.push({name:'拟合曲线',color:'#534A4A',kind:'fit'});
            if(this.layers.peaks&&this.scans.some(s=>s.peaks.length))labels.push({name:'峰位',color:'#766958',kind:'peak'});
            for(const s of labels){
                const text=this.fitText(s.name,Math.max(50,width*.50),14), space=this.measure(text,14)+32;
                if(lx+space>right && lx>left){lx=left;ly+=20;}
                legend.push({x:lx,y:ly,text,color:s.color,kind:s.kind});lx+=space;
            }
            const top=ly+34, rowHeight=refs.length?Math.min(29,Math.max(9,(bottom-top)*.22/refs.length)):0;
            const hklTop=bottom-rowHeight*refs.length, mainBottom=Math.max(top+1,hklTop-(refs.length?8:0));
            const normWindow=this.roi||[this.lo,this.hi];
            let min=Infinity,max=-Infinity;
            const series=this.scans.map(s=>{
                const lim=this.normalization==='local'?extrema(s.trace,...normWindow):s.extent;
                const mag=lim.max>0?lim.max:(finite(lim.min)&&lim.min<0?Math.abs(lim.min):0);
                const factor=this.normalization==='raw'?1:(mag?100/mag:null);
                const visible=extrema(s.trace,this.lo,this.hi);
                if(factor!==null && finite(visible.min)){min=Math.min(min,visible.min*factor);max=Math.max(max,visible.max*factor);}
                if(factor!==null && this.layers.fitted)for(const fit of s.fits){
                    const lim=extrema(fit,this.lo,this.hi);
                    if(finite(lim.min)){min=Math.min(min,lim.min*factor);max=Math.max(max,lim.max*factor);}
                }
                return {s,factor,offset:0};
            });
            min=finite(min)?Math.min(0,min):0;max=finite(max)?Math.max(0,max):1;
            const span=max-min||1, gap=this.mode==='stacked'?span*this.gap:0;
            series.forEach((item,i)=>{item.offset=i*gap;});
            const y1=this.yRange?.[0]??(min-span*.025), y2=this.yRange?.[1]??(max+Math.max(0,series.length-1)*gap+span*.09);
            const py=y=>mainBottom-(y-y1)*(mainBottom-top)/(y2-y1);
            return {w,h,left,right,width,bottom,top,mainBottom,legend,rowHeight,hklTop,refs,series,
                px:x=>left+(x-this.lo)*width/(this.hi-this.lo),py,
                unmapY:y=>y1+(mainBottom-y)*(y2-y1)/(mainBottom-top),hasIntensity:this.scans.length>0,
                xt:ticks(this.lo,this.hi,width/78),yt:ticks(y1,y2,(mainBottom-top)/57)};
        }
        render(p,l,c) {
            const {left,right,top,mainBottom:base,width,bottom,px,py}=l;
            const line=(x,y,x2,y2,color,w=1,dash=[])=>p.path([[x,y],[x2,y2]],color,w,dash);
            for(const t of l.legend){
                if(t.kind==='peak')p.path([[t.x+3,t.y-3],[t.x+7,t.y+2],[t.x+11,t.y-3]],t.color,1.4);
                else line(t.x,t.y,t.x+14,t.y,t.color,t.kind?1.4:2,t.kind?[4,2]:[]);
                p.text(t.x+18,t.y,t.text,{size:14,color:c.text});
            }
            const unit=this.normalization==='raw'?'counts':(this.normalization==='local'?'局部最大值 = 100%':'全谱最大值 = 100%');
            const offset=this.mode==='stacked'&&l.series.length>1?' · 纵向偏移':'';
            p.text(left,top-13,'强度 / '+unit+offset,{size:14,color:c.ink});
            if(this.roi&&this.roi[1]>this.lo&&this.roi[0]<this.hi){
                const x1=px(Math.max(this.roi[0],this.lo)),x2=px(Math.min(this.roi[1],this.hi));
                if(x2-x1<width-2)p.rect(x1,top,x2-x1,base-top,'#FFFAEF');
                line(x1,top,x1,base,'#C59549',.8,[3,4]);line(x2,top,x2,base,'#C59549',.8,[3,4]);
            }
            for(const x of l.xt){
                const cx=px(x);line(cx,top,cx,bottom,c.grid,.75,[2,4]);
                p.text(cx,bottom+12,labelTicks(x),{align:'center',size:14,color:c.text});
            }
            for(const y of l.yt){
                const cy=py(y);line(left,cy,right,cy,c.grid,.75,[2,4]);
                p.text(left-7,cy,labelTicks(y),{align:'right',size:14,color:c.text});
            }
            line(left,top,left,base,c.axis);line(left,bottom,right,bottom,c.axis);
            p.text((left+right)/2,l.h-10,'2θ (°)',{align:'center',color:c.ink,size:14,weight:600});
            p.clip(left,top,width,base-top);
            for(const {s,factor,offset} of l.series){
                if(factor===null)continue;
                if(this.mode==='stacked'&&l.series.length>1)line(left,py(offset),right,py(offset),'#EBE4D8',.65);
                const draw=(trace,color,weight,dash=[])=>{
                    const low=Math.max(0,lower(trace.x,this.lo)-1),high=Math.min(trace.x.length,lower(trace.x,this.hi)+2);
                    const pts=[];
                    for(let i=low;i<high;i++)pts.push(finite(trace.y[i])?[px(trace.x[i]),py(trace.y[i]*factor+offset)]:null);
                    if(pts.length===1&&pts[0])p.dots(pts,color,1.7);else p.path(pts,color,weight,dash);
                };
                draw(s.trace,s.color,1.65);
                if(this.layers.fitted)for(const f of s.fits)draw(f,'#534A4A',.95,[3,4]);
                if(this.layers.peaks)for(const peak of s.peaks){
                    if(!finite(peak.x)||!finite(peak.y)||peak.x<this.lo||peak.x>this.hi)continue;
                    const x=px(peak.x),y=py(peak.y*factor+offset);
                    p.path([[x-3,y-8],[x,y-4],[x+3,y-8]],s.color,1.4);
                }
            }
            p.unclip();
            l.refs.forEach((r,j)=>{
                const y=l.hklTop+(j+1)*l.rowHeight-2,high=l.rowHeight-5;
                p.text(left-6,y-high*.45,this.fitText(r.name,left-9,14),{align:'right',size:14,color:r.color});
                line(left,y,right,y,c.zero,.7);
                for(const v of r.sticks){
                    if(v.x<this.lo)continue;if(v.x>this.hi)break;
                    const ratio=finite(v.intensity)&&r.max>0?clamp(v.intensity/r.max,0,1):1;
                    if(ratio>0)line(px(v.x),y,px(v.x),y-Math.max(1,ratio*high),r.color,1.2);
                }
            });
        }
        pointAt(pos) {
            if(!this.contains(pos)){this.clearHover();return;}
            const l=this.layout,x=this.toAngle(pos.x);let best=null;
            if(l.rowHeight&&pos.y>=l.hklTop){
                const r=l.refs[Math.min(l.refs.length-1,Math.floor((pos.y-l.hklTop)/l.rowHeight))];
                for(const stick of r?.sticks||[]){
                    const distance=Math.abs(l.px(stick.x)-pos.x);
                    if(distance<=9&&(!best||distance<best.distance)){
                        best={distance,point:{id:r.id,sample:r.name,x:stick.x,y:stick.intensity,reflection:stick}};
                    }
                }
            }else{
                for(const {s,factor,offset} of l.series){
                    if(factor===null||x<s.trace.x[0]||x>s.trace.x.at(-1))continue;
                    const k=lower(s.trace.x,x),i=k&&x-s.trace.x[k-1]<s.trace.x[k]-x?k-1:k;
                    const y=s.trace.y[i];
                    if(!finite(y))continue;
                    const distance=Math.abs(l.py(y*factor+offset)-pos.y);
                    if(!best||distance<best.distance)best={distance,point:{id:s.id,sample:s.name,x:s.trace.x[i],y,observed:y}};
                }
            }
            if(!best){this.clearHover();return;}
            this.hover={point:best.point,pos};this.onHover?.(best.point);this.schedule(false);
        }
        drawHover() {
            const {pos,point}=this.hover,l=this.layout,ctx=this.ctx;
            ctx.save();ctx.strokeStyle='#8E8270';ctx.lineWidth=.8;ctx.setLineDash([3,4]);
            ctx.beginPath();ctx.moveTo(l.px(point.x),l.top);ctx.lineTo(l.px(point.x),l.bottom);ctx.stroke();
            const r=point.reflection;
            const hkl=r&&[r.h,r.k,r.l].every(v=>v!=null)?'  ('+[r.h,r.k,r.l].join(' ')+')':'';
            const text=point.sample+'  '+point.x.toFixed(3)+'°  '+(finite(point.y)?fmt(point.y):'')+hkl;
            ctx.font='14px "Segoe UI","Microsoft YaHei",sans-serif';
            const box=Math.min(this.width-10,ctx.measureText(text).width+18);
            const x=clamp(pos.x+12,3,this.width-box-3),y=clamp(pos.y-32,3,this.height-29);
            ctx.fillStyle='#FFFFFF';ctx.fillRect(x,y,box,24);
            ctx.setLineDash([]);ctx.strokeStyle='#DAD0BD';ctx.strokeRect(x,y,box,24);
            ctx.textAlign='left';ctx.textBaseline='middle';ctx.fillStyle='#514A3E';
            ctx.fillText(this.fitText(text,box-12,14),x+6,y+12);ctx.restore();
        }
        exportHeader(p,w,c) {
            p.text(18,16,this.fitText(this.data.name,w-36,14),{color:c.ink,size:14,weight:600});
            return 29;
        }
        exportFooter() {return 0;}
        exportPng(filename) {return this.exportView('png',filename||'AprXRD_峰位分析');}
        exportSvg(filename) {return this.exportView('svg',filename||'AprXRD_峰位分析');}
    }
    window.AprAnalysisPlot=AprAnalysisPlot;
})();
