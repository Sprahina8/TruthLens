"""Local, traceable checks. Agreement with supplied records cannot establish authenticity."""
from collections import Counter, defaultdict
import csv
from decimal import Decimal, ROUND_HALF_UP
from io import StringIO
import re

from paper_figures import Value, NUMBER, extract_values, unit
from section_consistency import TITLE, SENTENCE
from plagiarism_skill import BIB, TAIL

RULES=("研究设计与结论","变化幅度","图表与正文","来源数据核对","图表比例复算","跨章节结论方向","图表相互核对")
TEMPLATE="对象,指标,数值,单位\n实验组,通过率,65,%\n2024年,营业收入,120,万元\n"
OBSERVATIONS="组别,是否通过\n实验组,是\n实验组,是\n实验组,否\n对照组,否\n"
GROWTH=re.compile(r"[从由](?P<a>\d{1,12}(?:\.\d{1,6})?)\s*(?P<u>万元|亿元|人|元|份|件|个|次|吨|分|台|%|％)?"
                  r"\s*(?:上升|增长|增加|提高|下降|降低|减少|变|升|降)?[至到]\s*(?P<b>\d{1,12}(?:\.\d{1,6})?)"
                  r"\s*(?P<v>万元|亿元|人|元|份|件|个|次|吨|分|台|%|％)?\s*[,，]\s*(?P<d>增长|增加|提高|上升|下降|降低|减少)"
                  r"(?:了|幅度为|率为)?\s*(?P<c>\d{1,6}(?:\.\d{1,6})?)\s*(?P<w>个百分点|%|％)")
DESIGN=re.compile(r"(?:采用|开展|进行|为|是|属于)(?:了|的|一项)?(?:横断面(?:研究|调查|设计)|观察性研究|相关性研究)")
CAUSAL=re.compile(r"(?:证明|证实|确认|表明).{0,45}(?:导致|造成|因果关系|直接引起)|(?:直接导致|是.{1,20}的根本原因)")
CAUTION=re.compile(r"未能|不能|不(?:能|足|可|存|会|代表)|尚未|无法|没有|并非|可能|假设|推测|既往|文献|有待|尚需|难以")
DIRECTION=re.compile(r"(?:结果显示[，,]?|研究发现[，,]?)?\s*"
                     r"(实验组|干预组|观察组|对照组)(?:的)?([\u4e00-\u9fff]{1,16}?)(显著)?"
                     r"(高于|低于)(实验组|干预组|观察组|对照组)(?:[（(][Pp][<>=＜＞≤≥]0?\.\d+[)）])?[。；;]?")


def observations(reader):
    groups=defaultdict(Counter)
    for i,row in enumerate(reader,2):
        if not row:
            continue
        if len(row)!=2 or not 0<len(row[0].strip())<=40 or row[1].strip() not in {"是","否","1","0"}:
            raise ValueError(f"CSV 第 {i} 行需要组别与是否通过（是、否、1 或 0）。")
        group=groups[row[0].strip()]
        if len(groups)>200:
            raise ValueError("请将核对数据控制在 200 个组别以内。")
        group["人数"]+=1
        group["通过人数"]+=int(row[1].strip() in ("是","1"))
    if not groups:
        raise ValueError("CSV 未提供可核对的记录。")
    out=[]
    for label,group in groups.items():
        total,passed=group["人数"],group["通过人数"]
        basis=f"CSV 汇总（{passed} 人通过，共 {total} 人）"
        for name,value,u in (("人数",Decimal(total),"人"),("通过人数",Decimal(passed),"人"),
                             ("通过率",Decimal(passed*100)/total,"%")):
            out.append(Value(label,name,value,u,basis))
    return out


def parse_source(raw):
    if not raw:
        return []
    if len(raw)>1_000_000:
        raise ValueError("核对数据请控制在 1 MB 内。")
    try:
        reader=csv.reader(StringIO(raw.decode("utf-8-sig")),strict=True)
        header=[c.strip() for c in next(reader,[])]
        if header==["组别","是否通过"]:
            return observations(reader)
        if header!=["对象","指标","数值","单位"]:
            raise ValueError("核对数据表头应为「对象,指标,数值,单位」，请使用下方模板。")
        values=[]
        seen=set()
        for i,cols in enumerate(reader,2):
            if not any(c.strip() for c in cols):
                continue
            if len(cols)!=4 or len(values)>=2000:
                raise ValueError(f"请检查 CSV 第 {i} 行。每行 4 列，最多 2000 条。")
            subject,metric,text,suffix=[c.strip() for c in cols]
            m=NUMBER.fullmatch(text)
            if (not subject or not metric or max(len(subject),len(metric),len(suffix))>40 or not m
                    or (suffix and m[2] and unit(suffix)!=unit(m[2]))):
                raise ValueError(f"CSV 第 {i} 行对象、指标、数值或单位有误。")
            suffix=unit(suffix or m[2] or "")
            key=(subject,metric,suffix)
            if key in seen:
                raise ValueError(f"CSV 第 {i} 行重复，请将组别、年份等合并写进对象列，区分口径。")
            seen.add(key)
            values.append(Value(subject,metric,Decimal(m[1]),suffix,f"CSV 第 {i} 行"))
    except (UnicodeError,csv.Error) as exc:
        raise ValueError("请提供 UTF-8 编码的 CSV 数据。") from exc
    if not values:
        raise ValueError("CSV 缺少可核对的数据行。")
    return values


def rounded(value,reported):
    return value.quantize(Decimal(1).scaleb(reported.as_tuple().exponent),rounding=ROUND_HALF_UP)


def change(m):
    a,b,c=map(Decimal,(m["a"],m["b"],m["c"]))
    u,v,w=map(unit,(m["u"] or "",m["v"] or "",m["w"]))
    if u and v and u!=v:
        return
    x,y=(a,b) if m["d"] in ("下降","降低","减少") else (b,a)
    if w=="个百分点":
        if (u or v)!="%":
            return
        expected=x-y
        formula=f"{x}% − {y}%"
    else:
        if not a:
            return False,"起点为 0，无法按起点计算相对变化率。"
        expected=(x-y)*100/a
        formula=f"({x} − {y}) ÷ {a} × 100%"
    result=rounded(expected,c)
    return result==c,f"{formula} ≈ {result}{w}，原文写作{m['d']}{c}{w}。"+("请核对方向与单位。" if result!=c else "")


def key(v):
    return v.subject,v.metric,v.unit


def describe(v):
    shown=f"{v.amount:.6f}".rstrip("0").rstrip(".") if v.origin.startswith("CSV 汇总") else f"{v.amount:f}"
    return f"{v.origin} · {v.subject}／{v.metric} {shown}{v.unit}"


def facts(sentence, labels):
    """Require a named object and a named metric in one clause, never pair by proximity."""
    refs=set(re.findall(r"[图表]\s*\d+(?:[-.]\d+)*",sentence))
    refs={re.sub(r"\s+","",r) for r in refs}
    for part in re.split("[,，。；;！？]",sentence):
        part=re.sub(r"^(?:(?:根据|如|由|见)?[图表]\s*\d+(?:[-.]\d+)*(?:显示|可知|表明|所示|中|可见)?[：:]?\s*)","",part.strip())
        if not part or len(part)>150:
            continue
        for size in range(1,min(len(part),40)+1):
            subject=part[:size]
            if subject not in labels:
                continue
            rest=part[size:].lstrip().removeprefix("的").lstrip()
            if "人数" in labels[subject] and (m:=re.fullmatch(r"(?:共有|共|有|为)?\s*(\d{1,12})\s*人",rest)):
                yield Value(subject,"人数",Decimal(m[1]),"人","正文"),refs
            for metric in labels[subject]:
                if not rest.startswith(metric):
                    continue
                tail=re.sub(r"^(?:为|达到|达|是|[:：=])?\s*","",rest[len(metric):].strip())
                m=NUMBER.fullmatch(tail)
                if m:
                    yield Value(subject,metric,Decimal(m[1]),unit(m[2] or ""),"正文"),refs


def evaluate(rows,tables,raw,kind,source=b""):
    original=parse_source(source)
    figures,notes=extract_values(rows,tables,raw,kind)
    by_key=defaultdict(list)
    labels=defaultdict(set)
    for v in figures+original:
        by_key[key(v)].append(v)
        labels[v.subject].add(v.metric)
    csv_rows={key(v):v for v in original}
    used=set()
    issues=[]
    stats=Counter()
    examples={}
    seen=set()

    def check(category,line,quote,detail,ok,kind):
        token=(category,line,quote,detail)
        if token in seen:
            return
        seen.add(token)
        stats[category]+=1
        if not ok:
            issues.append((line,kind,quote,detail))
        else:
            examples.setdefault(category,detail)

    def compare(v,other,line,quote):
        linked=other.origin.startswith("CSV")
        if linked:
            used.add(key(other))
        consistent=rounded(other.amount,v.amount)==v.amount
        detail=f"{describe(v)}\n{describe(other)}"
        if not consistent:
            detail+="\n请核对原始记录、统计范围和单位，确认哪一处需要修改。"
        check(RULES[3 if linked else 6 if v.caption else 2],line,quote,detail,consistent,
              "与核对数据不一致" if linked else "图表数值待核实")

    groups=defaultdict(list)
    for v in figures:
        groups[v.caption,v.subject].append(v)
        if key(v) in csv_rows:
            compare(v,csv_rows[key(v)],v.line,rows[v.line-1][0])
    for group in groups.values():
        metrics={x.metric:x for x in group}
        if len(group)!=len(metrics):
            continue
        for total_name,part_name,rate_name in (("人数","通过人数","通过率"),("总人数","通过人数","通过率"),
                                               ("发放份数","回收份数","回收率"),("回收份数","有效份数","有效率")):
            if not {total_name,part_name,rate_name}<=metrics.keys():
                continue
            a,b,r=(metrics[n] for n in (total_name,part_name,rate_name))
            if a.unit!=b.unit or r.unit!="%":
                continue
            valid=a.amount>0 and 0<=b.amount<=a.amount and a.amount==int(a.amount) and b.amount==int(b.amount)
            expected=rounded(100*b.amount/a.amount,r.amount) if valid else None
            formula=f"{b.amount} ÷ {a.amount} × 100% ≈ {expected}%" if valid else "请核对分母及分子范围。"
            check(RULES[4],r.line,rows[r.line-1][0],describe(r)+"\n"+formula,
                  valid and expected==r.amount,"图表比例待核实")
            break

    # Compare two objects only if the author explicitly presents them as the same data.
    paired=set()
    index=defaultdict(lambda:defaultdict(list))
    for v in figures:
        index[v.caption][key(v)].append(v)
    directions=defaultdict(lambda:defaultdict(list))
    designs=[]
    conclusions=[]
    section=""
    for i,row in enumerate(rows,1):
        text=row[0]
        if BIB.fullmatch(text) or TAIL.fullmatch(text):
            break
        heading=TITLE.fullmatch(text)
        if heading:
            section=heading[1]
            text=heading[2] or ""
        elif row[2] or row[1].lower().startswith(("heading","标题")):
            section=""
        for match in SENTENCE.finditer(text):
            sentence=match[0].strip()
            if not sentence:
                continue
            link=re.search(r"(图\s*\d+(?:[-.]\d+)*)\s*(?:和|与|及|、)\s*(表\s*\d+(?:[-.]\d+)*)"
                           r"(?:的)?(?:数据|结果|数值)(?:完全)?(?:相同|一致)",sentence)
            if link:
                chart,table=(re.sub(r"\s+","",s) for s in link.groups())
                if (chart,table) not in paired:
                    paired.add((chart,table))
                    for item,values in index[table].items():
                        matches=index[chart].get(item,[])
                        if len(values)==len(matches)==1:
                            compare(values[0],matches[0],i,sentence)
            direction=DIRECTION.fullmatch(re.sub(r"\s+","",sentence))
            if direction and section and direction[1]!=direction[5] and not re.search("未|不|无|并非|可能",direction[2]):
                first,metric,_,sign,last=direction.groups()
                subjects=tuple(sorted((first,last)))
                higher=first if sign=="高于" else last
                directions[subjects,metric][section].append((i,sentence,higher))
            if not CAUTION.search(sentence):
                if section in ("方法","研究方法","材料与方法") and DESIGN.search(sentence) and not re.search("随机对照|纵向|干预实验",sentence):
                    designs.append((i,sentence))
                elif section in ("摘要","结论","讨论") and CAUSAL.search(sentence):
                    conclusions.append((i,sentence))
            for m in GROWTH.finditer(sentence):
                result=change(m)
                if result:
                    ok,detail=result
                    check(RULES[1],i,m[0],detail,ok,"变化幅度计算有误")
            if labels and re.search(r"\d",sentence):
                for v,refs in facts(sentence,labels):
                    choices=[x for x in by_key.get(key(v),[]) if x.caption and (not refs or x.caption in refs)]
                    if (v.metric=="人数" and kind=="docx" and len(choices)==1 and choices[0].caption.startswith("表")
                            and re.fullmatch(r"实验组|对照组|观察组|干预组",v.subject)
                            and re.search(v.subject+r"\s*(?:共|有|为)?\s*\d+\s*人",sentence)):
                        choices=[]  # Already handled by the Word table group-size rule.
                    if len(choices)==1:
                        compare(v,choices[0],i,sentence)
                    elif len(choices)>1:
                        notes.append(f"第 {i} 段的{v.subject}{v.metric}对应多条图表记录，请明确编号或统计范围。")
                    if key(v) in csv_rows:
                        compare(v,csv_rows[key(v)],i,sentence)
    for (_,metric),by_section in directions.items():
        anchors=[records[0] for records in by_section.values() if len(records)==1]
        for i,quote,higher in anchors[1:]:
            line,other,previous=anchors[0]
            same=higher==previous
            check(RULES[5],i,quote,f"第 {line} 段「{other}」\n{metric}的高低方向"
                  +("相同。" if same else "相反。请确认两处是否采用相同时间点和指标口径。"),same,"跨章节结论方向待核实")
    if len(designs)==1:
        for i,quote in conclusions:
            line,design=designs[0]
            check(RULES[0],i,quote,f"方法 · 第 {line} 段「{design}」\n结论使用了因果措辞。请核对是否有时间顺序、混杂因素控制或额外实验支持，否则建议限定为相关关系。",
                  False,"因果推断待核实")
    if figures and not stats[RULES[2]] and not stats[RULES[6]]:
        notes.append("已读取图表数值，未找到能与正文唯一对应的对象、指标及单位。")
    if original and len(used)<len(original):
        notes.append(f"核对表中还有 {len(original)-len(used)} 项指标没有对应记录，未作判断。")
    return issues,dict(counts=dict(stats),examples=examples,values=len(figures),
                       linked=len(used),provided=len(original),notes=list(dict.fromkeys(notes))[:25])
