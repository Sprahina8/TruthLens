"""Reproducible checks using the same matchers as the manuscript page."""
from integrity_review import review
from paper_match import compare_passages
from plagiarism_skill import citation_matches
from semantic_review import semantic_review
from validation_samples import SAMPLES, CHINESE_VARIANTS, CONTRASTS
from local_semantic import local_review


GROUPS = ("直接复制", "英文改写", "英译中", "带出处的引文", "独立对照")
SOURCES = [(s.doi,s.original) for s in SAMPLES]


def local_cases():
    rows=[]
    for item in SAMPLES:
        quote=f'“{item.original}” [1]\n参考文献\n[1] {item.authors}. {item.doi}'
        for group,text in zip(GROUPS,(item.original,item.paraphrase,item.translation,quote,item.control)):
            (hits,total,_),mask,counts=compare_passages(text,SOURCES,detailed=True)
            by_source=dict(zip((name for name,_ in SOURCES),counts))
            target=by_source[item.doi]
            near,_=review(text,SOURCES)
            close=any(name==item.doi for name,*_ in near)
            bib,candidates=citation_matches(text,mask)
            quoted=sum(c.hits for c in candidates)
            if group=="直接复制":
                passed=target==total
            elif group=="带出处的引文":
                passed=target>0 and quoted>0 and hits-bib-quoted==0
            elif group=="独立对照":
                passed=not hits and not near
            else:
                passed=close  # Partial exact overlap alone does not identify paraphrase.
            rows.append({"场景":group,"主题":item.topic,"DOI":item.doi,"符合检查条件":passed,
                         "原来源逐字命中":target,"有效字符":total,"原来源近似候选":close,
                         "全部来源命中":hits,"全部来源近似候选数":len(near),
                         "待确认引文字数":quoted,"确认后剩余命中":hits-bib-quoted if quoted else None,
                         "测试文本":text,"摘要原句":item.original,"出处":item.authors})
    return rows


def summarize(rows):
    conditions=("原句全部有效字符命中对应来源","对应来源进入近似措辞候选",
                "对应来源进入近似措辞候选","引文被标出，模拟确认后没有剩余重合","六份来源均无文字或近似命中")
    result=[]
    for group,condition in zip(GROUPS,conditions):
        subset=[r for r in rows if r["场景"]==group]
        count=sum(r["符合检查条件"] for r in subset)
        result.append({"场景":group,"检查条件":condition,"符合条件":f"{count} / {len(subset)}"})
    return result


def run_ai_trial(client=None):
    # One 18-sentence run stays inside the normal 20-pair limit. The model
    # receives the texts only, never the labels or associated DOI.
    cases=[(group,text,s.doi) for s in SAMPLES for group,text in
           (("英文改写",s.paraphrase),("英译中",s.translation),("独立对照",s.control))]
    paper="\n".join(t for _,t,_ in cases)
    findings,note=(semantic_review(client,paper,SOURCES) if client is not None
                   else local_review(paper,SOURCES))
    rows=[]
    for group,text,doi in cases:
        result=next((r for r in findings if r["original"]==text),None)
        if not result:
            status="未返回相似候选"
        elif result.get("label")=="表述冲突待核":
            status="表述冲突待核"
        elif group=="独立对照":
            status="对照出现候选，请复核"
        else:
            status="找回对应来源" if result["source"]==doi else "指向其他来源"
        rows.append({"场景":group,"结果":status,"测试文本":text,"预期来源":doi if group!="独立对照" else "",
                     "模型候选":result["source"] if result else "","判断依据":result["reason"] if result else ""})
    return rows,note


def depth_checks():
    """Use public examples only, with a known pair outside both old samples."""
    pairs,_=local_review("\n".join(s.original for s in SAMPLES),
                         [(s.doi,s.translation) for s in SAMPLES])
    reverse=sum(any(p["source"]==s.doi and p["original"]==s.original and p["label"]=="跨语言重合"
                    and p["direction"]=="中译英" for p in pairs) for s in SAMPLES)
    s=SAMPLES[0]
    paper=["每周五由图书管理员整理归还的书籍并清点数量。"]*100
    refs=["The city museum published a new map of its exhibition halls."]*400
    paper[87]=s.translation
    refs[281]=s.original
    stats={}
    pairs,_=local_review("\n".join(paper),[(s.doi,"\n".join(refs))],stats=stats)
    expected=any(p["original"]==s.translation and p["reference"]==s.original and
                 p["direction"]=="英译中" and p["label"]=="跨语言重合" for p in pairs)
    return {"中译英找回原出处":f"{reverse} / {len(SAMPLES)}",
            "正文片段":f"{stats['segments']} / 100","来源片段":f"{stats['references']} / 400",
            "正文第 88 句与来源第 282 句":"已找回" if expected else "未找回"}


def run_local_checks():
    rows,_=run_ai_trial()
    for cases,labels in ((CHINESE_VARIANTS,("中文改写","中文同主题对照")),(CONTRASTS,("表述冲突",))):
        sources=[(str(i),case[0]) for i,case in enumerate(cases)]
        paper="\n".join(t for case in cases for t in case[1:])
        findings,_=local_review(paper,sources)
        for i,case in enumerate(cases):
            for label,text in zip(labels,case[1:]):
                hit=next((r for r in findings if r["original"]==text),None)
                if not hit:
                    result="未返回相似候选"
                elif hit["label"]=="表述冲突待核":
                    result="表述冲突待核"
                elif label=="中文同主题对照":
                    result="对照出现候选，请复核"
                elif label=="表述冲突":
                    result="误列为相似候选"
                else:
                    result="找回对应来源" if hit["source"]==str(i) else "指向其他来源"
                rows.append({"场景":label,"结果":result,"测试文本":text,"预期来源":case[0],
                             "模型候选":hit["reference"] if hit else "","判断依据":hit["reason"] if hit else ""})
    return rows
