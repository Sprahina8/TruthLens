"""Check public metadata independently of optional model judgements."""
import re
from urllib.parse import quote
from academic_db import api_json, clean, first_text
from plagiarism_skill import DOI, bibliography_span, reference_rows as references
from paper_match import normalize
from semantic_review import assess

MARK=re.compile(r"[\[［〔](\d{1,6}(?:[ \t]*[,，;；–-][ \t]*\d{1,6})*)[\]］〕]")
YEAR=re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")


def claims(paper):
    body=paper[:bibliography_span(paper)[0]]
    for m in MARK.finditer(body):
        line=body[max(0,m.start()-450):m.start()].strip().rstrip("。.")
        sentence=re.split(r"[。！!？?\n]|\.\s",line)[-1].strip()
        for item in re.split(r"[,，;；]",m[1]):
            bounds=[int(x) for x in re.split("[-–]",item)]
            for num in range(bounds[0],min(bounds[0]+50,bounds[-1]+1)):
                yield num,sentence,m.start(),m.end()


def lookup(entry):
    doi=DOI.search(entry)
    params={"rows":1 if doi else 3,"select":"DOI,title,author,issued,abstract"}
    if doi:
        params["filter"]="doi:"+doi[0]
    else:
        params["query.bibliographic"]=" ".join(entry.split())[:180]
    results=api_json("https://api.crossref.org/works",params,"Crossref")["message"]["items"]
    norm=normalize(entry)[0]
    for record in results:
        title=clean(first_text(record.get("title")))
        key=normalize(title)[0]
        uid=record.get("DOI","")
        same_title=len(key)>=6 and key in norm
        if not uid or (doi and uid.casefold()!=doi[0].casefold()) or (not doi and not same_title):
            continue
        family=first_text((record.get("author") or [{}])[0].get("family"))
        date=record.get("issued",{}).get("date-parts") or [[]]
        year=str(date[0][0]) if date[0] else ""
        warnings=[]
        bare=re.sub(r"(?i)(?:https?://(?:dx\.)?doi\.org/|doi\s*[:：]\s*)", "", DOI.sub("",entry))
        if doi and not same_title and len(normalize(bare)[0])>=8:
            warnings.append("题名未完整匹配")
        if year and YEAR.search(bare) and year not in bare:
            warnings.append("年份不同")
        if family and len(bare.strip())>=8 and family.casefold() not in bare.casefold():
            warnings.append("首位作者姓氏未匹配")
        return dict(title=title or "题名缺失",doi=uid,author=family,year=year,
                    status="、".join(warnings) if warnings else ("DOI 已匹配" if doi else "题名候选，需确认"),
                    url="https://doi.org/"+quote(uid,safe='/'),abstract=clean(first_text(record.get("abstract"))))
    return dict(status="未找到匹配记录，需人工核实")


def audit_references(paper,client=None,limit=8):
    entries=references(paper)
    mentions=list(claims(paper))
    ids=[i for i,_ in entries if i is not None]
    known=set(ids)
    used={i for i,_,_,_ in mentions}
    rows=[]
    if ids or not entries:
        for i,s,a,b in mentions:
            if i not in known:
                rows.append(dict(entry=f"[{i}] {s}",status="缺少对应的文末编号",start=a,stop=b))
                if len(rows)>=30:
                    break
    ordered=sorted(entries,key=lambda e:e[0] not in used)
    pending=[]
    failures=0
    for i,entry in ordered[:limit]:
        row=dict(entry=(f"[{i}] " if i is not None else "")+entry[:500])
        rows.append(row)
        if i is not None and ids.count(i)>1:
            row["status"]="重复编号，无法确定引文归属"
            continue
        if failures>=2:
            row["status"]="连接连续失败，已暂停核查，请稍后重试"
            continue
        try:
            row.update(lookup(entry))
            failures=0
        except (ValueError, OSError, IndexError, KeyError,TypeError,AttributeError):
            failures+=1
            row["status"]="元数据请求失败，可重试"
        abstract=row.pop("abstract","")
        location=next(((s,a,b) for num,s,a,b in mentions if num==i and len(s)>=6),None)
        if location:
            sentence,a,b=location
            row.update(claim=sentence,start=a,stop=b)
            if client and abstract and row.get("status")=="DOI 已匹配":
                pending.append((row,abstract[:2200]))
            elif client:
                row["support"]="缺少已匹配的 DOI 或可用摘要，未判断"
    if pending:
        try:
            answers=assess(client,[(row["claim"],abstract) for row,abstract in pending],citation=True)
        except Exception:
            answers={}
        for j,(row,abstract) in enumerate(pending):
            x=answers.get(j)
            if x is None:
                row["support"]="未取得有效模型证据"
            else:
                row.update(support=x.label,reason=x.reason[:250],
                           evidence=x.quote if x.quote and x.quote in abstract else "")
    return rows,(f"文末识别 {len(entries)} 条，优先核查前 {min(len(entries),limit)} 条被引或候选记录。"
                 "内容核查仅检查编号引用的首条可定位主张和已匹配 DOI 的摘要，元数据匹配不代表结论成立。")
