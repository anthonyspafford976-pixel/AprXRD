"""Offline, static Origin/Excel tables. All payload cells are values, never formulas."""
from collections import Counter
import csv
from io import BytesIO, StringIO
import json
import math
import re
from xml.etree import ElementTree as X
from zipfile import ZipFile, ZIP_DEFLATED


SHEET = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
RELS = "http://schemas.openxmlformats.org/package/2006/relationships"
OFFICE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
TYPES = "http://schemas.openxmlformats.org/package/2006/content-types"
ILLEGAL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def compact(value):
    """Compact text for supplementary metadata and CSV provenance."""
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def phase_key(row):
    return tuple(row.get(k) for k in ("h","k","l","two_theta"))


def tables(body, csv_mode):
    samples = body.get("samples") or []
    if not samples or not all(isinstance(s,dict) and s.get("id") for s in samples):
        raise ValueError("导出需要有序的样品列表。")
    ids = [s["id"] for s in samples]
    id_set = set(ids)
    if len(id_set) != len(ids):
        raise ValueError("样品列表中存在相同 ID。")
    def by_sample(key):
        records = {}
        for i,r in enumerate(body.get(key) or []):
            identity = r.get("id",r.get("sample_id",ids[i] if i<len(ids) else None))
            if identity not in id_set or identity in records:
                raise ValueError("分析结果的样品 ID 不匹配或重复。")
            records[identity] = r
        return records
    fit = by_sample("fit")
    tex = by_sample("texture")
    cond = body.get("conditions") or {}
    if not isinstance(cond,dict):
        raise ValueError("分析条件须为字段表。")
    refs = body.get("reflections") or []
    if not (fit or tex):
        raise ValueError("请先完成局部峰或取向分析。")
    fc = {**cond,**(cond.get("fit") or {})}
    tc = {**cond,**(cond.get("texture") or {})}
    unit = "counts" if tc.get("method")=="height" else "counts·°"
    base = [("样品","","按工作站顺序"),("2θ","°","拟合峰中心"),("Δ2θ","°","实测峰位减参考峰位"),
            ("d","Å","布拉格间距"),("FWHM","°","实测峰半高宽"),("Scherrer D","nm","仪器宽度为零时为表观尺寸"),
            ("R²","1","净强度拟合优度"),("净峰高","counts","局部峰顶高于背景的强度"),
            ("峰面积","counts·°","单峰拟合积分面积"),("η","1","洛伦兹比例"),("校正 FWHM","°","扣除仪器展宽"),
            ("P","1","目标族实测强度分数"),("P₀","1","目标族随机粉末分数"),("Lotgering F","1","(P−P₀)/(1−P₀)"),
            ("Harris N","条","实际参与 TC 归一化的反射数")]
    keys = {}
    for s in samples:
        for r in tex.get(s["id"],{}).get("rows",[]):
            key = phase_key(r)
            if r.get("tc_selected",True):
                keys[key] = None
    multiplicity = Counter(key[:3] for key in keys)
    for key in keys:
        h,k,l,angle = key
        suffix = f" @{angle}°" if multiplicity[key[:3]]>1 else ""
        base.append((f"TC ({h} {k} {l}){suffix}","1",f"Harris 系数，参考 2θ = {angle}°"))
    base.extend([("拟合说明","","缺值或警告原因"),("取向说明","","反射缺失、重叠或无效 I₀"),
                 ("λ₁（峰拟合）","Å","实测峰使用的波长"),("λ₁（取向）","Å","取向分析使用的波长"),
                 ("峰窗口下限","°","拟合起始 2θ"),("峰窗口上限","°","拟合终止 2θ"),
                 ("参考峰位","°","用于计算 Δ2θ"),("峰位参考","","第一样品或 CIF 反射"),
                 ("K","1","Scherrer 形状因子"),("仪器 FWHM","°","仪器展宽"),
                 ("Kα₂ 剥离（峰拟合）","","此窗口使用的处理"),("λ₂（峰拟合）","Å","Kα₂ 波长"),
                 ("I₂/I₁（峰拟合）","1","双线强度比"),("Kα₂ 剥离（取向）","","反射强度使用的处理"),
                 ("取向范围下限","°","反射选择起点"),("取向范围上限","°","反射选择终点"),
                 ("目标晶面族","","Lotgering 目标族"),("强度方法","","积分面积或净峰高"),
                 ("参考 CIF","","来源或文件标识"),("样品 ID","","工作站输入标识")])
    if csv_mode:
        base.extend([("逐峰测量","","JSON，含本样品每个 hkl、窗口、I、I₀、TC 与排除原因"),
                     ("批次条件","","首行列出完整分析设置"),("批次参考反射","","首行列出编辑后的参考反射")])
    summary = [list(r) for r in zip(*base)]
    detail = [
        ["样品","样品 ID","h","k","l","参考 2θ","I₀","实测净强度","TC","目标族","选入 TC","窗口下限","窗口上限","说明"],
        ["","","","","","°","相对强度",unit,"1","","","°","°",""],
        ["当前样品","输入标识","晶面指数","晶面指数","晶面指数","参考位置","输入或编辑值","扣除局部线性背景",
         "Harris 系数","匹配的晶面族","参与归一化","实测边界","实测边界","未纳入或缺值原因"]]
    def pair(v):
        return list(v) if isinstance(v,(list,tuple)) and len(v)==2 else [None,None]
    def note(r):
        messages = [r.get(k,"") for k in ("reason","f_reason","tc_reason")]
        messages.extend(r.get("warnings") or [])
        return "；".join(dict.fromkeys(str(v) for v in messages if v))
    def on_off(v):
        return None if v is None else ("开启" if v else "关闭")
    for i,s in enumerate(samples):
        sid = s["id"]
        sample = s.get("name") or sid
        a,b = fit.get(sid,{}),tex.get(sid,{})
        by_hkl = {phase_key(r):r for r in b.get("rows",[])}
        refer = fc.get("reference")
        if refer is None and a and fit.get(ids[0],{}).get("ok"):
            refer = fit[ids[0]].get("center")
        label = fc.get("reference_label") or ("首个样品" if fc.get("reference") is None else "CIF 参考峰位")
        method = tc.get("method")
        row = [sample,*[a.get(k) for k in ("center","delta_2theta","d_angstrom","fwhm","scherrer_nm","r_squared",
                                            "height","area","eta","corrected_fwhm")],
               *[b.get(k) for k in ("p","p0","f","tc_n")],
               *[by_hkl.get(key,{}).get("tc") for key in keys],note(a),note(b),
               a.get("wavelength",fc.get("wavelength")) if a else None,tc.get("wavelength") if b else None,
               *pair(a.get("roi",fc.get("roi")) if a else None),refer if a else None,label if a else None,
               a.get("scherrer_k",fc.get("scherrer_k")) if a else None,
               a.get("instrument_fwhm",fc.get("instrument_fwhm")) if a else None,
               on_off(a.get("stripped",fc.get("strip_ka2"))) if a else None,
               fc.get("lambda2") if a else None,fc.get("ratio") if a else None,
               on_off(tc.get("strip_ka2")) if b else None,*pair(tc.get("range") if b else None),
               tc.get("family") if b else None,{"area":"积分面积","height":"净峰高"}.get(method,method) if b else None,
               tc.get("cif_source") or tc.get("cif") or fc.get("cif_source") or fc.get("cif"),sid]
        if csv_mode:
            row += [compact(b.get("rows",[])) if b else None,compact(cond) if i==0 else None,compact(refs) if i==0 else None]
        summary.append(row)
        for r in b.get("rows",[]):
            detail.append([sample,sid,*[r.get(k) for k in ("h","k","l","two_theta","i0","intensity","tc")],
                           on_off(r.get("target")),on_off(r.get("tc_selected",True)),*pair(r.get("roi")),note(r) or r.get("reference_note")])
    refsheet=[["h","k","l","参考 2θ","I₀","选入 TC","重合线","等价反射","窗口下限","窗口上限","原始条目"],
              ["","","","°","相对强度","","","","°","°",""],
              ["晶面指数","晶面指数","晶面指数","编辑后角度","编辑后参考强度","Harris 选择","简并或重合",
               "对称等价 hkl","手动窗口","手动窗口","保留全部输入字段"]]
    for r in refs:
        refsheet.append([*[r.get(k) for k in ("h","k","l","two_theta","i0")],on_off(r.get("tc_selected",True)),
                         on_off(r.get("overlap")),compact(r.get("equivalents",[])),*pair(r.get("roi")),compact(r)])
    settings=[["条件字段","值"],["",""],["含各面板运行时的设置","数值保持原始精度"]]
    def flatten(path, value):
        if isinstance(value,dict):
            if not value: settings.append([path,"{}"])
            for k,v in value.items():
                flatten(path+"."+k if path else k,v)
        elif isinstance(value,list) and len(compact(value))>1000:
            for j,v in enumerate(value):
                flatten(f"{path}[{j}]",v)
        else:
            settings.append([path,compact(value) if isinstance(value,list) else value])
    flatten("",cond)
    return [("批量汇总",summary),("逐峰强度",detail),("参考反射",refsheet),("分析条件",settings)]


def inline(value):
    s = ILLEGAL.sub("",str(value))
    if len(s.encode("utf-16-le"))>65534:
        raise ValueError("单个 Excel 文本单元格超过 32,767 字符，请改用 CSV。")
    return s


def column_name(n):
    output = ""
    while n:
        n, digit = divmod(n-1,26)
        output = chr(65+digit)+output
    return output


def worksheet(rows):
    ws=X.Element("worksheet",xmlns=SHEET)
    widths=[max(12,min(32,2*len(str(s))+3)) for s in rows[0]]
    if len(widths)>16384 or len(rows)>1048576:
        raise ValueError("数据超过 Excel 工作表的行列数，请改用 CSV。")
    X.SubElement(ws,"dimension",ref="A1:"+column_name(len(widths))+str(len(rows)))
    views=X.SubElement(ws,"sheetViews")
    view=X.SubElement(views,"sheetView",workbookViewId="0",showGridLines="0")
    X.SubElement(view,"pane",ySplit="3",topLeftCell="A4",activePane="bottomLeft",state="frozen")
    cols=X.SubElement(ws,"cols")
    for i,w in enumerate(widths,1):
        X.SubElement(cols,"col",min=str(i),max=str(i),width=str(max(w,22) if i==1 else w),customWidth="1")
    sheet_data=X.SubElement(ws,"sheetData")
    for i,values in enumerate(rows,1):
        row=X.SubElement(sheet_data,"row",r=str(i))
        if i==3: row.set("ht","30");row.set("customHeight","1")
        for j,value in enumerate(values,1):
            if value is None or isinstance(value,float) and not math.isfinite(value):
                continue
            attrs={"r":column_name(j)+str(i),"s":str(i) if i<=3 else "0"}
            c=X.SubElement(row,"c",attrs)
            if isinstance(value,bool):
                c.set("t","b");X.SubElement(c,"v").text="1" if value else "0"
            elif isinstance(value,(int,float)):
                X.SubElement(c,"v").text=str(value)
            else:
                c.set("t","inlineStr")
                t=X.SubElement(X.SubElement(c,"is"),"t",{"{http://www.w3.org/XML/1998/namespace}space":"preserve"})
                t.text=inline(value)
    return ws


def styles():
    root=X.Element("styleSheet",xmlns=SHEET)
    fonts=X.SubElement(root,"fonts",count="3")
    for rgb,bold in [("FF292921",False),("FFFFFFFF",True),("FF665F52",False)]:
        f=X.SubElement(fonts,"font")
        if bold: X.SubElement(f,"b")
        X.SubElement(f,"sz",val="10");X.SubElement(f,"color",rgb=rgb);X.SubElement(f,"name",val="Microsoft YaHei")
    fills=X.SubElement(root,"fills",count="4")
    for kind,color in [("none",None),("gray125",None),("solid","FF514A3B"),("solid","FFF4EFE5")]:
        pattern=X.SubElement(X.SubElement(fills,"fill"),"patternFill",patternType=kind)
        if color: X.SubElement(pattern,"fgColor",rgb=color);X.SubElement(pattern,"bgColor",indexed="64")
    X.SubElement(X.SubElement(root,"borders",count="1"),"border")
    attrs={"numFmtId":"0","fontId":"0","fillId":"0","borderId":"0"}
    X.SubElement(X.SubElement(root,"cellStyleXfs",count="1"),"xf",attrs)
    xfs=X.SubElement(root,"cellXfs",count="4")
    for i,(font,fill) in enumerate([(0,0),(1,2),(2,3),(2,3)]):
        el=X.SubElement(xfs,"xf",{**attrs,"xfId":"0","fontId":str(font),"fillId":str(fill),
                                 "applyFont":"1","applyFill":"1"})
        if i==3:
            el.set("applyAlignment","1");X.SubElement(el,"alignment",wrapText="1",vertical="center")
    X.SubElement(X.SubElement(root,"cellStyles",count="1"),"cellStyle",name="Normal",xfId="0",builtinId="0")
    return root


def export_table(body):
    """Generate a static, metadata-free .xlsx or UTF-8 BOM .csv using stdlib only."""
    format_name = body.get("format")
    if format_name not in ("xlsx","csv"):
        raise ValueError("导出格式须为 xlsx 或 csv。")
    data = tables(body, format_name=="csv")
    if format_name=="csv":
        text=StringIO(newline="")
        writer=csv.writer(text)
        for row in data[0][1]:
            # Signed numeric results remain numbers. User strings stay inert when opened in Excel.
            writer.writerow([("'"+v if v.lstrip().startswith(("=","+","-","@")) or v.startswith(("\t","\r","\n")) else v)
                             if isinstance(v,str) else v for v in row])
        return text.getvalue().encode("utf-8-sig")
    content=X.Element("Types",xmlns=TYPES)
    X.SubElement(content,"Default",Extension="rels",ContentType="application/vnd.openxmlformats-package.relationships+xml")
    X.SubElement(content,"Default",Extension="xml",ContentType="application/xml")
    mime="application/vnd.openxmlformats-officedocument.spreadsheetml."
    for part,ending in [("/xl/workbook.xml","sheet.main+xml"),("/xl/styles.xml","styles+xml")]:
        X.SubElement(content,"Override",PartName=part,ContentType=mime+ending)
    package=X.Element("Relationships",xmlns=RELS)
    X.SubElement(package,"Relationship",Id="rId1",Type=OFFICE+"/officeDocument",Target="xl/workbook.xml")
    workbook=X.Element("workbook",{"xmlns":SHEET,"xmlns:r":OFFICE})
    sheets=X.SubElement(workbook,"sheets")
    relationships=X.Element("Relationships",xmlns=RELS)
    X.SubElement(relationships,"Relationship",Id="style",Type=OFFICE+"/styles",Target="styles.xml")
    buffer=BytesIO()
    with ZipFile(buffer,"w",compression=ZIP_DEFLATED) as z:
        def put(path,element):
            z.writestr(path,X.tostring(element,encoding="utf-8",xml_declaration=True))
        for i,(name,rows) in enumerate(data,1):
            filename=f"worksheets/sheet{i}.xml";rid=f"rId{i}"
            X.SubElement(sheets,"sheet",{"name":name,"sheetId":str(i),"r:id":rid})
            X.SubElement(relationships,"Relationship",Id=rid,Type=OFFICE+"/worksheet",Target=filename)
            X.SubElement(content,"Override",PartName="/xl/"+filename,ContentType=mime+"worksheet+xml")
            put("xl/"+filename,worksheet(rows))
        put("[Content_Types].xml",content);put("_rels/.rels",package)
        put("xl/workbook.xml",workbook);put("xl/_rels/workbook.xml.rels",relationships);put("xl/styles.xml",styles())
    return buffer.getvalue()
