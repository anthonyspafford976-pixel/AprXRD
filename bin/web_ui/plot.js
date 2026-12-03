/* Measured powder profiles. Canvas and SVG share the same transforms and geometry. */
(() => {
    'use strict';

    const defaults = Object.freeze({
        observed: '#3B74A8', calculated: '#D65A47', background: '#9C9283', difference: '#6874A6',
        grid: '#EFE9DC', zero: '#D8CEBA', axis: '#B8AD99', text: '#605A51', ink: '#302E29',
        canvas: '#FFFDF9', surface: '#FFFFFF', brush: '#CE684A',
    });
    const phaseColors = ['#2F9B7A', '#D99018', '#7C60B8', '#5787A9', '#B66F87', '#7B8044'];
    const fieldNames = {observed: '实测', calculated: '计算', background: '背景', difference: '差值'};
    const fields = Object.keys(fieldNames);
    const font = '"Segoe UI","Microsoft YaHei",Arial,sans-serif';
    const fmt = new Intl.NumberFormat('en-US', {maximumFractionDigits: 3});
    const fmtTick = new Intl.NumberFormat('en-US', {maximumFractionDigits: 8});
    const number = n => n !== 0 && Math.abs(n) < .00001 ? n.toExponential(1) : fmtTick.format(+n.toPrecision(9));
    const clamp = (n, a, b) => Math.min(b, Math.max(a, n));
    const finite = Number.isFinite;
    const NS = 'http://www.w3.org/2000/svg';
    const esc = value => String(value).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&apos;'}[c]));
    const decimal = n => +n.toFixed(3);
    const scaleInfo = {
        linear: {label: '线性', transform: v => v, inverse: t => t, valid: () => true},
        sqrt: {label: '平方根', transform: Math.sqrt, inverse: t => t * t, valid: v => v >= 0},
        log: {label: '对数', transform: Math.log10, inverse: t => 10 ** t, valid: v => v > 0},
    };

    function sortedIndex(xs, v) {
        let a = 0, b = xs.length;
        while (a < b) {
            const m = Math.floor((a + b) / 2);
            if (xs[m] < v) a = m + 1;
            else b = m;
        }
        return a;
    }

    function ticks(lo, hi, target) {
        const raw = (hi - lo) / Math.max(1, target);
        if (!finite(raw) || raw <= 0) return [];
        const magnitude = 10 ** Math.floor(Math.log10(raw));
        const norm = raw / magnitude;
        const step = magnitude * (norm < 1.45 ? 1 : norm < 3 ? 2 : norm < 7 ? 5 : 10);
        const result = [];
        const start = Math.ceil(lo / step - 1e-10);
        const length = Math.min(100, Math.floor(hi / step + 1e-10) - start + 1);
        for (let i = 0; i < length; i++) result.push((start + i) * step);
        return result;
    }

    function yTicks(kind, lo, hi, target) {
        if (kind === 'linear') return ticks(lo, hi, target);
        if (kind === 'sqrt') return ticks(lo, hi, target).filter(t => t >= 0).map(t => t ** 2);
        const span = hi - lo;
        if (span < .4) return ticks(10 ** lo, 10 ** hi, target);
        const result = [];
        const orderStep = Math.max(1, Math.ceil(span / Math.max(2, target)));
        const factors = span < target * .45 ? [1, 2, 5] : [1];
        for (let k = Math.floor(lo / orderStep) * orderStep; k <= Math.ceil(hi); k += orderStep) {
            for (const factor of factors) {
                const v = factor * 10 ** k, t = Math.log10(v);
                if (finite(v) && t >= lo && t <= hi) result.push(v);
            }
        }
        return result.length ? result : ticks(10 ** lo, 10 ** hi, target);
    }

    /* Both painters implement the primitives used by the plot. Null vertices break a trace at
       missing values and outside the real-valued domain of the selected scale. */
    class CanvasPainter {
        constructor(ctx) { this.c = ctx; }
        rect(x, y, w, h, fill) { this.c.fillStyle = fill; this.c.fillRect(x, y, w, h); }
        text(x, y, content, {color, size = 14, weight = 400, align = 'left'} = {}) {
            const c = this.c;
            c.font = weight + ' ' + size + 'px ' + font;
            c.textAlign = align; c.textBaseline = 'middle'; c.fillStyle = color;
            c.fillText(content, x, y);
        }
        path(points, color, thickness = 1, dash = []) {
            const c = this.c;
            c.strokeStyle = color; c.lineWidth = thickness; c.lineJoin = 'round'; c.lineCap = 'round';
            c.setLineDash(dash); c.beginPath();
            let start = true;
            for (const pair of points) {
                if (!pair) { start = true; continue; }
                if (start) c.moveTo(...pair); else c.lineTo(...pair);
                start = false;
            }
            c.stroke(); c.setLineDash([]);
        }
        dots(points, color, radius) {
            const c = this.c;
            c.fillStyle = color; c.beginPath();
            for (const pair of points) if (pair) {
                const [x, y] = pair; c.moveTo(x + radius, y); c.arc(x, y, radius, 0, 2 * Math.PI);
            }
            c.fill();
        }
        clip(x, y, w, h) { this.c.save(); this.c.beginPath(); this.c.rect(x, y, w, h); this.c.clip(); }
        unclip() { this.c.restore(); }
    }

    class SvgPainter {
        constructor() { this.commands = []; this.n = 0; }
        rect(x, y, width, height, fill) {
            this.commands.push('<rect x="' + decimal(x) + '" y="' + decimal(y) + '" width="' + decimal(width) +
                '" height="' + decimal(height) + '" fill="' + esc(fill) + '"/>');
        }
        text(x, y, content, {color, size = 14, weight = 400, align = 'left'} = {}) {
            const anchor = {left:'start', center:'middle', right:'end'}[align];
            this.commands.push('<text x="' + decimal(x) + '" y="' + decimal(y) + '" fill="' + esc(color) +
                '" font-family="' + esc(font) + '" font-size="' + size + '" font-weight="' + weight +
                '" text-anchor="' + anchor + '" dominant-baseline="central">' + esc(content) + '</text>');
        }
        path(points, color, thickness = 1, dash = []) {
            const tokens = [];
            let start = true;
            for (const pair of points) {
                if (!pair) { start = true; continue; }
                tokens.push((start ? 'M' : 'L') + decimal(pair[0]) + ' ' + decimal(pair[1])); start = false;
            }
            if (!tokens.length) return;
            this.commands.push('<path d="' + tokens.join(' ') + '" fill="none" stroke="' + esc(color) +
                '" stroke-width="' + thickness + '" stroke-linejoin="round" stroke-linecap="round"' +
                (dash.length ? ' stroke-dasharray="' + dash.join(' ') + '"' : '') + '/>');
        }
        dots(points, color, radius) {
            const elements = points.filter(Boolean).map(([x,y]) =>
                '<circle cx="' + decimal(x) + '" cy="' + decimal(y) + '" r="' + radius + '"/>');
            this.commands.push('<g fill="' + esc(color) + '">' + elements.join('') + '</g>');
        }
        clip(x, y, w, h) {
            const id = 'clip' + ++this.n;
            this.commands.push('<defs><clipPath id="' + id + '"><rect x="' + decimal(x) + '" y="' + decimal(y) +
                '" width="' + decimal(w) + '" height="' + decimal(h) + '"/></clipPath></defs><g clip-path="url(#' + id + ')">');
        }
        unclip() { this.commands.push('</g>'); }
    }

    async function pngAt300Dpi(canvas) {
        const blob = await new Promise((resolve, reject) => canvas.toBlob(
            data => data ? resolve(data) : reject(Error('生成 PNG 失败。')), 'image/png'));
        const bytes = new Uint8Array(await blob.arrayBuffer());
        const src = new DataView(bytes.buffer), chunk = new Uint8Array(21), d = new DataView(chunk.buffer);
        d.setUint32(0, 9); chunk.set([112,72,89,115], 4);
        d.setUint32(8, 11811); d.setUint32(12, 11811); chunk[16] = 1;
        let crc = 0xffffffff;
        for (const byte of chunk.subarray(4,17)) {
            crc ^= byte;
            for (let bit = 0; bit < 8; bit++) crc = (crc >>> 1) ^ ((crc & 1) ? 0xedb88320 : 0);
        }
        d.setUint32(17, (crc ^ 0xffffffff) >>> 0);
        const parts = [bytes.slice(0,8)];
        for (let offset = 8; offset < bytes.length;) {
            const end = offset + src.getUint32(offset) + 12;
            const code = String.fromCharCode(...bytes.subarray(offset + 4, offset + 8));
            if (code !== 'pHYs') parts.push(bytes.slice(offset,end));
            if (code === 'IHDR') parts.push(chunk);
            offset = end;
        }
        return new Blob(parts, {type:'image/png'});
    }

    class AprChart {
        constructor(canvas, options = {}) {
            this.canvas = canvas; this.ctx = canvas.getContext('2d');
            this.buffer = document.createElement('canvas');
            this.onHover = options.onHover; this.onViewChange = options.onViewChange;
            this.layers = {observed:true, calculated:true, background:true, difference:true, reflections:true};
            this.scale = 'linear'; this.tool = 'zoom'; this.data = null;
            this.groups = []; this.drag = null; this.hover = null; this.yRange = null;
            this.layout = null; this.frame = 0; this.dirty = true;
            this.canvas.style.touchAction = 'none';
            this.bindEvents();
            this.observer = new ResizeObserver(() => this.resize());
            this.observer.observe(canvas);
            this.resize();
        }

        bindEvents() {
            const canvas = this.canvas;
            const local = event => {
                const box = canvas.getBoundingClientRect();
                return {x:event.clientX - box.left, y:event.clientY - box.top};
            };
            canvas.addEventListener('wheel', event => {
                const p = local(event);
                if (!this.contains(p)) return;
                event.preventDefault();
                const amount = event.deltaY * (event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? this.height : 1);
                this.zoom(Math.exp(-clamp(amount, -250, 250) * .0028), this.toAngle(p.x));
                this.clearHover();
            }, {passive:false});
            canvas.addEventListener('pointerdown', event => {
                const p = local(event);
                if (event.button !== 0 || this.drag || !this.contains(p)) return;
                const pan = event.shiftKey || this.tool === 'pan';
                this.drag = {start:p, end:p, lo:this.lo, hi:this.hi, pan, id:event.pointerId,
                    forceY:event.altKey, selectY:false};
                canvas.setPointerCapture(event.pointerId); canvas.style.cursor = pan ? 'grabbing' : 'crosshair';
                this.clearHover(); this.schedule(false);
            });
            canvas.addEventListener('pointermove', event => {
                const p = local(event), d = this.drag;
                if (!d) { this.pointAt(p); return; }
                if (d.id !== event.pointerId || !this.layout) return;
                this.updateBrush(p);
                if (d.pan) {
                    const offset = (p.x - d.start.x) * (d.hi - d.lo) / this.layout.width;
                    this.setView(d.lo - offset, d.hi - offset);
                } else this.schedule(false);
            });
            canvas.addEventListener('pointerup', event => {
                const d = this.drag;
                if (!d || d.id !== event.pointerId) return;
                const end = local(event), l = this.layout;
                this.updateBrush(end);
                if (!d.pan && l && Math.abs(d.start.x - end.x) >= 6) {
                    const x1 = clamp(Math.min(d.start.x,end.x), l.left,l.right);
                    const x2 = clamp(Math.max(d.start.x,end.x), l.left,l.right);
                    if (d.selectY) {
                        const top = clamp(Math.min(d.start.y,end.y),l.top,l.mainBottom);
                        const bottom = clamp(Math.max(d.start.y,end.y),l.top,l.mainBottom);
                        if (bottom>top) this.yRange = [l.unmapY(bottom),l.unmapY(top)];
                    } else {
                        this.yRange = null;
                    }
                    if (x2 > x1) this.setView(this.toAngle(x1),this.toAngle(x2));
                }
                this.finishDrag();
            });
            canvas.addEventListener('lostpointercapture', () => this.finishDrag());
            canvas.addEventListener('pointercancel', () => { this.finishDrag(); this.clearHover(); });
            canvas.addEventListener('pointerleave', () => { if (!this.drag) this.clearHover(); });
            canvas.addEventListener('dblclick', () => this.reset());
        }

        updateBrush(p) {
            const d=this.drag,l=this.layout;
            d.end=p;
            d.selectY=!d.pan && l?.hasIntensity && d.start.y<=l.mainBottom &&
                Math.abs(p.y-d.start.y)>=(d.forceY?8:16);
        }
        finishDrag() { this.drag = null; this.updateCursor(); this.schedule(false); }
        updateCursor() { this.canvas.style.cursor = this.data ? (this.tool === 'pan' ? 'grab' : 'crosshair') : ''; }
        setTool(tool) {
            if (tool !== 'zoom' && tool !== 'pan') return;
            this.tool = tool; this.finishDrag();
        }
        setScale(scale) {
            if (!Object.hasOwn(scaleInfo,scale) || this.scale === scale) return;
            this.scale = scale; this.yRange = null; this.clearHover(); this.schedule();
        }
        setData(payload) {
            this.data = null; this.layout = null; this.groups = []; this.drag = null; this.clearHover();
            let x = payload?.x || [];
            if (x.length) {
                let values = Object.fromEntries(fields.map(k => [k,payload[k] || []]));
                if (x.some((v,i) => !finite(v) || (i && v < x[i-1]))) {
                    const order = Array.from(x,(_,i) => i).filter(i => finite(x[i])).sort((a,b) => x[a] - x[b]);
                    x = order.map(i => x[i]);
                    values = Object.fromEntries(fields.map(k => [k,values[k].length ? order.map(i => values[k][i]) : []]));
                }
                if (x.length) {
                    this.data = {x,...values,name:String(payload.name || 'XRD')};
                    const a = x[0], b = x[x.length-1];
                    this.bounds = a < b ? [a,b] : [a-.5,b+.5];
                    const groups = new Map();
                    for (const r of payload.reflections || []) {
                        if (!finite(r.x)) continue;
                        const name = String(r.phase || '物相');
                        if (!groups.has(name)) groups.set(name,[]);
                        groups.get(name).push(r);
                    }
                    this.groups = Array.from(groups,([name,refs]) => ({name,refs:refs.sort((a,b) => a.x-b.x)}));
                }
            }
            this.updateCursor(); this.reset();
        }
        setLayer(key, shown) {
            if (!Object.hasOwn(this.layers,key)) return;
            this.layers[key] = !!shown; this.clearHover(); this.schedule();
        }
        setView(lo, hi) {
            if (!this.data || !finite(lo) || !finite(hi) || hi <= lo) return;
            const [a,b] = this.bounds, span = clamp(hi-lo,(b-a)/10000,b-a);
            this.lo = clamp(lo,a,b-span); this.hi = this.lo+span;
            this.onViewChange?.({lo:this.lo,hi:this.hi}); this.schedule();
        }
        zoom(factor, anchor = (this.lo + this.hi) / 2) {
            if (this.data && finite(factor) && factor > 0) this.setView(anchor-(anchor-this.lo)/factor,anchor+(this.hi-anchor)/factor);
        }
        reset() {
            this.yRange = null; this.clearHover();
            if (this.data) this.setView(...this.bounds); else this.schedule();
        }
        resize() {
            const rect = this.canvas.getBoundingClientRect();
            this.width = rect.width; this.height = rect.height; this.dpr = window.devicePixelRatio || 1;
            const w = Math.round(rect.width*this.dpr), h = Math.round(rect.height*this.dpr);
            for (const c of [this.canvas,this.buffer]) {
                if (c.width !== w) c.width = w;
                if (c.height !== h) c.height = h;
            }
            this.schedule();
        }
        schedule(rebuild = true) {
            if (rebuild) this.dirty = true;
            if (!this.frame) this.frame = requestAnimationFrame(() => { this.frame=0; this.draw(); });
        }
        palette() {
            const css = getComputedStyle(this.canvas);
            const colors = Object.fromEntries(Object.entries(defaults).map(([k,v]) =>
                [k,css.getPropertyValue('--plot-'+k).trim() || v]));
            colors.bragg = phaseColors.map((fallback,i) => css.getPropertyValue('--plot-bragg'+(i+1)).trim() || fallback);
            return colors;
        }
        contains(p) {
            const l = this.layout;
            return this.data && l && p.x >= l.left && p.x <= l.right && p.y >= l.top && p.y <= l.bottom;
        }
        toAngle(x) { return this.lo + (x-this.layout.left) / this.layout.width * (this.hi-this.lo); }
        clearHover() {
            this.canvas.removeAttribute('title');
            if (!this.hover) return;
            this.hover = null; this.onHover?.(null); this.schedule(false);
        }
        pointAt(pos) {
            const l = this.layout;
            if (l?.rowHeight && pos.x < l.left && pos.y >= l.hklTop && pos.y < l.bottom) {
                this.clearHover();
                const group = this.groups[Math.floor((pos.y-l.hklTop)/l.rowHeight)];
                if (group) this.canvas.title = group.name;
                return;
            }
            if (!this.contains(pos)) { this.clearHover(); return; }
            const angle = this.toAngle(pos.x), xs = this.data.x;
            const next = Math.min(xs.length-1,sortedIndex(xs,angle));
            const i = next && angle-xs[next-1] < xs[next]-angle ? next-1 : next;
            const point = {x:xs[i]};
            for (const key of fields) point[key] = finite(this.data[key][i]) ? this.data[key][i] : null;
            if (l.rowHeight && pos.y >= l.hklTop && pos.y < l.bottom) {
                const group = this.groups[Math.floor((pos.y-l.hklTop)/l.rowHeight)];
                if (group) {
                    point.phase = group.name;
                    let tolerance = 6*(this.hi-this.lo)/l.width;
                    for (const r of group.refs) {
                        const d = Math.abs(angle-r.x);
                        if (d <= tolerance) { tolerance=d; point.reflection=r; }
                        if (r.x > angle+tolerance) break;
                    }
                    this.canvas.title = group.name;
                }
            } else this.canvas.removeAttribute('title');
            this.hover = {point,pos}; this.onHover?.(point); this.schedule(false);
        }

        measure(text, size = 14) { this.ctx.font = size+'px '+font; return this.ctx.measureText(text).width; }
        fitText(text, limit, size) {
            if (this.measure(text,size) <= limit) return text;
            let result = String(text);
            while (result.length && this.measure(result+'…',size)>limit) result=result.slice(0,-1);
            return result+'…';
        }

        layoutFor(w,h) {
            if (!this.data || w < 135 || h < 125) return null;
            const data = this.data, sc = scaleInfo[this.scale];
            const first = Math.max(0, sortedIndex(data.x,this.lo)-1), end = Math.min(data.x.length,sortedIndex(data.x,this.hi)+2);
            const rows = this.layers.reflections ? this.groups.length : 0;
            const top = h < 210 ? 24 : 32, bottom = h-(h<210?36:44);
            const rowHeight = rows ? Math.min(17,(bottom-top)*.22/rows) : 0;
            const hklTop = bottom-rowHeight*rows;
            const showDiff = this.layers.difference && data.difference.some(finite);
            const diffHeight = showDiff ? Math.max(20,Math.min(104,(hklTop-top)*.23)) : 0;
            const diffBottom = hklTop-(rows ? 7 : 0), diffTop = diffBottom-diffHeight;
            const mainBottom = diffTop-(showDiff ? (h<210?16:23) : 0);
            let low = Infinity, high = -Infinity, diffAbs = 0, excluded = false;
            const enabled = fields.filter(k => this.layers[k] && data[k].length);
            for (const key of enabled) {
                for (let i=first; i<end; i++) {
                    const val = data[key][i];
                    if (!finite(val)) continue;
                    if (key === 'difference') { diffAbs=Math.max(diffAbs,Math.abs(val)); continue; }
                    if (!sc.valid(val)) { excluded=true; continue; }
                    low=Math.min(low,val); high=Math.max(high,val);
                }
            }
            const hasIntensity = low !== Infinity;
            const kind = this.scale;
            const lower = kind === 'log' ? 1 : 0;
            if (!hasIntensity) {low=lower;high=lower+1;}
            let a=sc.transform(kind === 'log' ? low : Math.min(0,low)), b=sc.transform(high);
            const span = b-a || Math.max(Math.abs(b)*.1,1);
            if (kind==='log' || a<0) a-=span*.035;
            b+=span*.055;
            if (this.yRange) [a,b]=this.yRange.map(sc.transform);
            const mainTicks = hasIntensity ? yTicks(kind,a,b,Math.max(2,(mainBottom-top)/56)) : [];
            const dMax = diffAbs*1.06 || 1;
            const decade = 10 ** Math.floor(Math.log10(dMax));
            const dTick = diffAbs ? ([5,2,1].find(mult => mult*decade<=dMax) || 1)*decade : 0;
            const residualTicks = diffHeight >= 42 && dTick ? [-dTick,0,dTick] : [0];
            const labelSize = 14;
            const tickWidth=Math.max(0,...mainTicks.concat(showDiff?residualTicks:[]).map(t=>this.measure(number(t),labelSize)));
            const phaseWidth = rows ? Math.max(...this.groups.map(g=>this.measure(g.name,14))) : 0;
            const left=Math.ceil(Math.min(w*.36,Math.max(w<320?35:48,tickWidth+15,Math.min(phaseWidth+15,w*.22,130))));
            const right=w-(w<320?13:20), width=right-left;
            const px = x => left+(x-this.lo)/(this.hi-this.lo)*width;
            const py = val => mainBottom-(sc.transform(val)-a)/(b-a)*(mainBottom-top);
            const unmapY = v => sc.inverse(a+(mainBottom-v)/(mainBottom-top)*(b-a));
            const dy = val => (diffTop+diffBottom)/2-val/dMax*diffHeight/2;
            return {w,h,first,end,enabled,left,right,width,top,bottom,mainBottom,showDiff,diffTop,diffBottom,rows,rowHeight,
                hklTop,residualTicks,mainTicks,labelSize,hasIntensity,excluded,px,py,dy,unmapY};
        }

        render(p,l,colors) {
            const {left,right,width,top,mainBottom,bottom,px,py,dy}=l;
            const txt = (x,y,t,o={}) => p.text(x,y,t,{color:colors.text,size:l.labelSize,...o});
            const line = (x1,y1,x2,y2,c,thin=1,dash=[]) => p.path([[x1,y1],[x2,y2]],c,thin,dash);
            const unit = this.scale === 'linear' ? '强度 / counts' : '强度 / counts  ·  '+scaleInfo[this.scale].label+'刻度';
            txt(left,top-16,unit,{weight:600,color:colors.ink});
            if (l.excluded) {
                const note=this.scale==='log'?'仅显示 I > 0':'仅显示 I ≥ 0';
                if (this.measure(unit,l.labelSize)+this.measure(note,l.labelSize)+12<width) txt(right,top-16,note,{align:'right',size:14});
            }
            if (l.showDiff) p.rect(left,l.diffTop,width,l.diffBottom-l.diffTop,colors.surface);
            for (const v of l.mainTicks) {
                const y=py(v); line(left,y,right,y,colors.grid,.8,[2,5]);
                txt(left-8,y,number(v),{align:'right'});
            }
            for (const x of ticks(this.lo,this.hi,Math.max(2,width/78))) {
                const u=px(x);
                line(u,top,u,mainBottom,colors.grid,.8,[2,5]);
                line(u,bottom,u,bottom+4,colors.axis);
                txt(u,bottom+15,number(x),{align:'center'});
            }
            line(left,top,left,mainBottom,colors.axis,.9);
            line(left,mainBottom,right,mainBottom,colors.axis,.9);
            line(left,bottom,right,bottom,colors.axis,.9);
            txt((left+right)/2,l.h-9,'2θ (°)',{align:'center',color:colors.ink,size:14,weight:600});
            if (l.showDiff) {
                txt(left,l.diffTop-10,'差值 / counts   (Obs − Calc)',{color:colors.difference,weight:600,size:14});
                line(left,dy(0),right,dy(0),colors.zero,1);
                for (const v of l.residualTicks) txt(left-8,dy(v),number(v),{align:'right',size:14});
            }
            const sc=scaleInfo[this.scale];
            const n=l.end-l.first;
            const obsRadius=n*2.4<=width?1.85:1.16;
            for (const key of ['observed','calculated','background','difference']) {
                if (!l.enabled.includes(key)) continue;
                const isDiff=key==='difference';
                p.clip(left,isDiff?l.diffTop:top,width,isDiff?l.diffBottom-l.diffTop:mainBottom-top);
                const values=this.data[key], coords=[];
                for (let i=l.first;i<l.end;i++) {
                    const v=values[i];
                    coords.push(finite(v)&&(isDiff||sc.valid(v)) ? [px(this.data.x[i]),isDiff?dy(v):py(v)] : null);
                }
                if (key==='observed') p.dots(coords,colors[key],obsRadius);
                else if (n===1) p.dots(coords,colors[key],1.85);
                else {
                    p.path(coords,colors[key],key==='calculated'?1.45:1.05,key==='background'?[5,3]:[]);
                    // An isolated valid sample surrounded by gaps has no line segment.
                    const isolated=coords.filter((point,i)=>point && !coords[i-1] && !coords[i+1]);
                    if (isolated.length) p.dots(isolated,colors[key],1.35);
                }
                p.unclip();
            }
            if (l.excluded&&!l.hasIntensity) txt((left+right)/2,(top+mainBottom)/2,'该视野内没有适用此刻度的强度',{align:'center'});
            if (l.rows) {
                this.groups.forEach((g,k)=>{
                    const y=l.hklTop+(k+.5)*l.rowHeight, color=colors.bragg[k%colors.bragg.length];
                    if (l.rowHeight>=14) txt(left-8,y,this.fitText(g.name,left-13,14),{align:'right',size:14,color});
                    const marks=[];
                    for (const r of g.refs) {
                        if (r.x<this.lo) continue;
                        if (r.x>this.hi) break;
                        marks.push([px(r.x),y-l.rowHeight*.27],[px(r.x),y+l.rowHeight*.27],null);
                    }
                    p.path(marks,color,1.1);
                });
            }
        }

        draw() {
            const w=this.width,h=this.height;
            if (!w || !h || !this.buffer.width || !this.buffer.height) return;
            if (this.dirty) {
                this.colors=this.palette();
                const c=this.buffer.getContext('2d');c.setTransform(this.dpr,0,0,this.dpr,0,0);
                const p=new CanvasPainter(c);p.rect(0,0,w,h,this.colors.canvas);
                this.layout=this.layoutFor(w,h);
                if (this.layout) this.render(p,this.layout,this.colors);
                this.dirty=false;
            }
            const c=this.ctx;c.setTransform(1,0,0,1,0,0);c.drawImage(this.buffer,0,0);c.setTransform(this.dpr,0,0,this.dpr,0,0);
            if (!this.layout) return;
            if (this.drag&&!this.drag.pan) this.drawBrush();
            else if (this.hover) this.drawHover();
        }

        drawBrush() {
            const d=this.drag,l=this.layout,c=this.ctx,end=clamp(d.end.x,l.left,l.right);
            const x=Math.min(d.start.x,end),w=Math.abs(d.start.x-end);
            if (w<2) return;
            const y1=d.selectY?clamp(Math.min(d.start.y,d.end.y),l.top,l.mainBottom):l.top;
            const y2=d.selectY?clamp(Math.max(d.start.y,d.end.y),l.top,l.mainBottom):l.bottom;
            c.save();c.fillStyle=this.colors.brush;c.globalAlpha=.1;c.fillRect(x,y1,w,y2-y1);
            c.globalAlpha=.86;c.strokeStyle=this.colors.brush;c.setLineDash([4,3]);c.strokeRect(x+.5,y1+.5,w-1,y2-y1);c.restore();
        }

        drawHover() {
            const {point,pos}=this.hover,l=this.layout,c=this.ctx,p=new CanvasPainter(c);
            const x=l.px(point.x);if (x<l.left||x>l.right) return;
            p.path([[x,l.top],[x,l.bottom]],this.colors.axis,1,[3,4]);
            if (this.layers.observed&&finite(point.observed)&&scaleInfo[this.scale].valid(point.observed)) {
                const y=l.py(point.observed);
                if (y>=l.top&&y<=l.mainBottom) p.dots([[x,y]],this.colors.observed,3.2);
            }
            const lines=['2θ   '+point.x.toFixed(3)+'°'];
            for (const k of fields) if (this.layers[k]&&finite(point[k])) lines.push(fieldNames[k]+'   '+fmt.format(point[k]));
            if (point.phase) lines.push(point.phase);
            const r=point.reflection;
            if (r) lines.push('('+[r.h,r.k,r.l].join(' ')+')   '+r.x.toFixed(3)+'°');
            const widest=Math.min(this.width-16,Math.max(...lines.map(t=>this.measure(t)))+20);
            const height=lines.length*18+12;
            const bx=clamp(pos.x+16+widest<this.width?pos.x+16:pos.x-widest-13,5,this.width-widest-5);
            const by=clamp(pos.y-18,5,Math.max(5,this.height-height-5));
            c.save();c.beginPath();c.roundRect(bx,by,widest,height,5);
            c.shadowColor='#44382220';c.shadowBlur=10;c.shadowOffsetY=3;c.fillStyle=this.colors.canvas;c.fill();
            c.shadowColor='transparent';c.lineWidth=1;c.strokeStyle=this.colors.zero;c.stroke();c.restore();
            lines.forEach((t,i)=>p.text(bx+10,by+15+i*18,this.fitText(t,widest-18,14),
                {color:this.colors.ink,weight:i===0?600:400}));
        }

        exportHeader(p,w,colors) {
            const title=this.data.name.split(/[\\/]/).at(-1);
            p.text(18,17,this.fitText(title,w-36,14),{color:colors.ink,size:14,weight:600});
            let x=18,y=40;
            for (const key of fields) {
                if (!this.layers[key]||!this.data[key].length) continue;
                const text=fieldNames[key],size=this.measure(text,14)+42;
                if (x+size>w-10 && x>18) {x=18;y+=16;}
                if (key==='observed') p.dots([[x+3,y],[x+9,y],[x+15,y]],colors[key],1.5);
                else p.path([[x,y],[x+17,y]],colors[key],1.6,key==='background'?[4,2]:[]);
                p.text(x+22,y,text,{color:colors.text,size:14});x+=size;
            }
            return y+12;
        }

        exportFooter(p,w,h,colors) {
            if (!this.layers.reflections || !this.groups.length) return 0;
            let x=18,y=h+14;
            for (const [i,g] of this.groups.entries()) {
                const label=g.name,limit=Math.max(60,w-46);
                const chunks=[];
                let part='';
                for (const char of label) {
                    if (part && this.measure(part+char,14)>limit) {chunks.push(part);part='';}
                    part+=char;
                }
                if (part) chunks.push(part);
                const itemWidth=Math.min(limit,this.measure(label,14))+33;
                if (x+itemWidth>w-8 && x>18) {x=18;y+=16;}
                const color=colors.bragg[i%colors.bragg.length];
                p.path([[x,y-4],[x,y+4],null,[x+4,y-4],[x+4,y+4]],color,1.25);
                for (const [j,chunk] of chunks.entries()) {
                    p.text(x+10,y,chunk,{color:colors.text,size:14});
                    if (j<chunks.length-1) y+=15;
                }
                x+=itemWidth;
            }
            return y-h+14;
        }

        async exportBlob(format) {
            if (!this.data) throw Error('请先打开谱图或精修结果。');
            const kind=String(format).toLowerCase();
            if (kind!=='svg'&&kind!=='png') throw Error('仅支持 SVG 和 PNG。');
            const w=this.width,h=this.height,l=this.layoutFor(w,h);
            if (!l) throw Error('请展开画布后导出。');
            const colors=this.palette();
            const sizing={text(){},path(){},dots(){}};
            const top=this.exportHeader(sizing,w,colors), footer=this.exportFooter(sizing,w,h,colors), total=h+top+footer;
            if (kind==='svg') {
                const p=new SvgPainter();p.rect(0,0,w,total,colors.canvas);this.exportHeader(p,w,colors);
                p.commands.push('<g transform="translate(0 '+top+')">');
                this.render(p,l,colors);this.exportFooter(p,w,h,colors);p.commands.push('</g>');
                const content='<svg xmlns="'+NS+'" width="'+decimal(w)+'" height="'+decimal(total)+'" viewBox="0 0 '+
                    decimal(w)+' '+decimal(total)+'"><title>'+esc(this.data.name)+'</title>'+p.commands.join('')+'</svg>';
                return new Blob([content],{type:'image/svg+xml;charset=utf-8'});
            }
            const image=document.createElement('canvas'),ratio=300/96;
            image.width=Math.ceil(w*ratio);image.height=Math.ceil(total*ratio);
            const c=image.getContext('2d');c.setTransform(ratio,0,0,ratio,0,0);
            const p=new CanvasPainter(c);p.rect(0,0,image.width/ratio,image.height/ratio,colors.canvas);
            this.exportHeader(p,w,colors);c.translate(0,top);this.render(p,l,colors);this.exportFooter(p,w,h,colors);
            return pngAt300Dpi(image);
        }
        async exportView(format, filename) {
            const ext=String(format).toLowerCase(),blob=await this.exportBlob(ext);
            const raw=filename || 'AprXRD_'+this.data.name.split(/[\\/]/).at(-1)+'_'+this.scale;
            const basename=String(raw).replace(/[<>:"/\\|?*]/g,'_');
            const a=document.createElement('a'),url=URL.createObjectURL(blob);
            a.href=url;a.download=basename.toLowerCase().endsWith('.'+ext)?basename:basename+'.'+ext;
            document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),15000);
        }
    }
    AprChart.colors=defaults;
    window.AprChart=AprChart;
})();
