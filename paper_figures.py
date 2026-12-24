"""Read labelled values from manuscript tables and embedded Word chart caches, offline."""
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from io import BytesIO
import posixpath
import re
from xml.etree import ElementTree as ET
from zipfile import ZipFile, BadZipFile

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
C = "{http://schemas.openxmlformats.org/drawingml/2006/chart}"
RID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
CAPTION = re.compile(r"^(图|表)\s*(\d+(?:[.-]\d+)*)(?=$|[\s：:])")
NUMBER = re.compile(r"([+-]?\d{1,15}(?:\.\d{1,9})?)\s*(%|％|人|例|份|亿元|万元|元|分|次|个|吨|件|名|秒|万|台)?")
COLUMN = re.compile(r"(.{1,40}?)(?:[（(](.+?)[）)])?$")


@dataclass(frozen=True)
class Value:
    subject: str
    metric: str
    amount: Decimal
    unit: str
    origin: str
    caption: str = ""
    line: int = 0


def unit(text):
    return {"％":"%", "名":"人"}.get(text,text)


def number(subject, column, text, origin, caption="", line=0):
    heading = COLUMN.fullmatch(column.strip())
    value = NUMBER.fullmatch(text.strip())
    if not heading or not value or not subject.strip():
        return
    name = heading[1].strip()
    fmt = unit(heading[2] or "")
    suffix = unit(value[2] or "")
    if fmt and suffix and fmt!=suffix:
        return
    if not (fmt or suffix):
        if name.endswith("人数") or name in ("样本量","总人数"):
            fmt="人"
        elif name.endswith("率") or name=="占比":
            # 0.8 and 80 are both common in unlabelled percentage columns.
            return
    return Value(subject.strip(),name,Decimal(value[1]),fmt or suffix,origin,caption,line)


def table_values(grid, label, line):
    if len(grid)<2 or not grid[0]:
        return []
    out=[]
    for i,row in enumerate(grid[1:],2):
        if len(row)!=len(grid[0]) or not row[0].strip():
            continue
        for col in range(1,len(row)):
            item=number(row[0],grid[0][col],row[col],f"{label} 第 {i} 行第 {col+1} 列",label,line)
            if item:
                out.append(item)
    return out


def chart_values(root, label, line):
    """Map category and value by point idx, never by XML position."""
    out=[]
    for series in root.iter(C+"ser"):
        title=series.find(C+"tx")
        if title is None:
            continue
        name=next((v.text for v in title.iter(C+"v") if v.text),None)
        cats,values=series.find(C+"cat"),series.find(C+"val")
        if not name or cats is None or values is None:
            continue
        labels={p.get("idx"):p.findtext(C+"v","") for p in cats.iter(C+"pt") if p.get("idx") is not None}
        if len(labels)!=len(list(cats.iter(C+"pt"))):
            continue
        fmt=values.findtext(".//"+C+"formatCode","")
        for pt in values.iter(C+"pt"):
            category=labels.get(pt.get("idx"))
            raw=pt.findtext(C+"v","")
            if not category or not raw or len(raw)>36:
                continue
            try:
                amount=Decimal(raw)
            except InvalidOperation:
                continue
            if not amount.is_finite() or not -12<=amount.adjusted()<=14:
                continue
            percent=bool(re.fullmatch(r"[0#.,]+%",fmt))
            text=format(round(amount*100 if percent else amount,9).normalize(),"f")+("%" if percent else "")
            item=number(category,name,text,f"{label} 系列「{name}」分类「{category}」",label,line)
            if item:
                out.append(item)
    return out


def docx_objects(raw, tables, notes):
    with ZipFile(BytesIO(raw)) as archive:
        budget=16_000_000
        def read(path):
            nonlocal budget
            info=archive.getinfo(path)
            budget-=info.file_size
            if budget<0:
                raise ValueError("图表数据超出读取限额")
            return ET.fromstring(archive.read(info))
        doc=read("word/document.xml")
        rels={}
        if "word/_rels/document.xml.rels" in archive.namelist():
            for rel in read("word/_rels/document.xml.rels"):
                if rel.get("TargetMode")!="External":
                    rels[rel.get("Id")]=posixpath.normpath(posixpath.join("word",rel.get("Target",""))).lstrip("/")
        objs=[]
        n=t=images=0
        from paper_upload import word_children, word_text
        for el in word_children(doc.find(W+"body")):
            if el.tag==W+"tbl":
                objs.append(("表",t))
                t+=1
            elif el.tag==W+"p":
                text=word_text(el).strip()
                for chart in el.iter(C+"chart"):
                    objs.append(("图",rels.get(chart.get(RID),"")))
                images+=sum(x.tag.endswith(("}blip","}imagedata")) for x in el.iter())
                if text:
                    n+=1
                    m=CAPTION.match(text)
                    objs.append(("段",("".join(m.groups()) if m else "",n)))
        if images:
            notes.append(f"检测到 {images} 个图片引用，未识别图片内的坐标或数字。")
        for idx,(kind,ref) in enumerate(objs):
            if kind=="段":
                continue
            before=objs[idx-1] if idx else None
            after=objs[idx+1] if idx+1<len(objs) else None
            neighbors=(before,after) if kind=="表" else (after,before)
            caption=next((x[1] for x in neighbors if x and x[0]=="段" and x[1][0].startswith(kind)),None)
            if not caption:
                notes.append(f"有{kind}缺少相邻题注，未推断编号。")
                continue
            label,line=caption
            if kind=="表":
                yield label,table_values(tables[ref],label,line)
            elif re.fullmatch(r"word/charts/chart[\w-]*\.xml",ref):
                try:
                    yield label,chart_values(read(ref),label,line)
                except (KeyError,ET.ParseError,ValueError):
                    notes.append(label+" 数据不可读。")
            else:
                notes.append(label+" 缺少内嵌数据，未访问外部链接。")


def pasted_objects(rows):
    for i,row in enumerate(rows):
        m=CAPTION.match(row[0])
        if not m:
            continue
        grid=[]
        for j in range(i+1,len(rows)):
            text=rows[j][0].strip()
            if "|" not in text and "\t" not in text:
                break
            cells=[v.strip() for v in re.split(r"\||\t",text.strip("|"))]
            if not all(re.fullmatch(r":?-{2,}:?",v) for v in cells):
                grid.append(cells)
        if grid:
            label="".join(m.groups())
            yield label,table_values(grid,label,i+1)


def extract_values(rows,tables,raw,kind):
    notes=[]
    captions=Counter("".join(m.groups()) for row in rows if (m:=CAPTION.match(row[0])))
    try:
        objects=list(docx_objects(raw,tables,notes) if kind=="docx" else pasted_objects(rows))
    except (KeyError,IndexError,TypeError,ValueError,ET.ParseError,BadZipFile,OSError,RuntimeError):
        return [],["未能解析内嵌图表，正文检查保留。"]
    counts=Counter(label for label,_ in objects)
    values=[]
    for label,items in objects:
        if counts[label]!=1 or captions[label]!=1:
            notes.append(label+" 对应多个对象或题注，已跳过。")
        elif not items:
            notes.append(label+" 未读到明确的对象、指标和数值。")
        else:
            values.extend(items)
    for label in captions.keys()-counts.keys():
        notes.append(label+" 只有题注或缺少可读数据。")
    return values,list(dict.fromkeys(notes))
