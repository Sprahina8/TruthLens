"""Optional online measurement. Run 'python validation_search.py' to print JSON.

Only public sample keywords go to providers. DOI is used for scoring, never
included in the search. This isolates retrieval from the matching tests.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
from xml.etree import ElementTree as ET

from academic_db import PLOS, search_records
from discovery import query_terms
from paper_match import compare_passages
from paper_sections import ranked, shingles
from validation_samples import SAMPLES


PROVIDERS=("Crossref","OpenAlex",PLOS)
# Short extracts from the respective Chinese journal abstracts.
CHINESE=(
    ("10.11821/dlxb202306008","高铁枢纽是引导城市空间发展的重要要素之一"),
    ("10.18306/dlkxjz.2026.08.007","基于人口迁徙数据、百度指数与铁路班次数据分别构建人口、信息和交通网络"),
    ("10.11821/dlxb201412009","在中国区域经济一体化进程不断加快的背景下,研究高速铁路对城市空间相互作用强度的影响"),
)
EXCERPTS=tuple((s.doi,s.original) for s in SAMPLES)+CHINESE


def probe(provider,doi,text):
    query=query_terms(text)
    item=dict(provider=provider,id=doi,query=query,rank=None,hits=0)
    try:
        records=search_records(provider,query)
        if not records and len(query.split())>1:
            item["fallback"]=query.split()[0]
            records=search_records(provider,item["fallback"])
        item["count"]=len(records)
        for rank,record in enumerate(ranked(records,shingles(text)),1):
            if record.doi.lower().removeprefix("https://doi.org/")!=doi.lower():
                continue
            item["rank"]=rank
            item["kind"]=record.kind
            item["hits"],item["total"],_=compare_passages(text,[(record.title,record.full_text or record.abstract)])
            break
    except (OSError,ValueError,KeyError,ET.ParseError):
        item["error"]="请求失败"
    return item


def measure():
    def collect(provider):
        return [probe(provider,doi,text) for doi,text in EXCERPTS]
    with ThreadPoolExecutor(max_workers=3) as pool:
        rows=[row for batch in pool.map(collect,PROVIDERS) for row in batch]
    return dict(date=datetime.now().astimezone().date().isoformat(),rows=rows)


def journal_trial():
    """Blind excerpt queries for the regression set, issue six and OpenAlex sample."""
    from chinese_journals import inventory, PROVIDER
    records,_=inventory()
    cases=[(doi,abstract[max(0,len(abstract)//2-25):len(abstract)//2+25])
           for doi,(_,year,issue,_,abstract) in records.items() if year==2025 and issue==6]
    extra=[(doi,abstract) for doi,(_,_,issue,_,abstract) in records.items() if not issue]
    picked=[(doi,text[len(text)//2-25:len(text)//2+25]) for doi,text in extra[::25]]
    rows=[]
    for group,examples in (("原三篇回归",CHINESE),("第六期抽样",cases),("OpenAlex 抽样",picked)):
        for doi,text in examples:
            result=probe(PROVIDER,doi,text)
            rows.append({"批次":group,"期刊":records[doi][0] if doi in records else "未索引",
                         "DOI":doi,"检索词":result["query"],"排名":result["rank"],
                         "前四条找回并完整命中":bool(0<(result["rank"] or 0)<=4 and
                                result["hits"] and result["hits"]==result.get("total"))})
    return rows


def retrieval_summary(rows):
    summary=[]
    for group,examples in (("英文",EXCERPTS[:len(SAMPLES)]),("中文",CHINESE)):
        for doi,_ in examples:
            attempts=[r for r in rows if r["id"]==doi]
            success={r["provider"] for r in attempts if "error" not in r and "count" in r}
            matched=[r for r in attempts if r["provider"] in success and 0<(r["rank"] or 0)<=4]
            summary.append({"语言":group,"论文":"https://doi.org/"+doi,
                            "检索词":attempts[0]["query"] if attempts else "",
                            "有响应的库":len(success),
                            "选入原文的库":"、".join(r["provider"] for r in matched) or
                                ("未找回" if len(success)==len(PROVIDERS) else "结果不完整"),
                            "完整命中原句":any(r["hits"]>0 and r["hits"]==r.get("total") for r in matched)})
    return summary


if __name__=="__main__":
    print(json.dumps(measure(),ensure_ascii=False,indent=2))


def fulltext_trial():
    """Known-source retrieval check, not a plagiarism accuracy estimate."""
    import chinese_fulltext
    from paper_match import compare_passages, normalize
    result=[]
    for paper in chinese_fulltext.inventory()[0]:
        text=normalize(paper["body"])[0]
        middle=len(text)//2
        excerpt=text[middle:middle+60]
        candidates,_=chinese_fulltext.candidates(excerpt)
        rank=next((i for i,r in enumerate(candidates,1) if r.url==paper["url"]),None)
        found=False
        if rank:
            source=candidates[rank-1]
            hits,total,_=compare_passages(excerpt,[(source.label,source.full_text)])
            found=hits==total==60
        field,journal=chinese_fulltext.JOURNALS[paper.get("journal","ccl")]
        result.append({"学科方向":field,"期刊或会议":journal,"题名":paper["title"],"卷号":paper["volume"],"出处":paper["url"],
                       "候选名次":rank,"找回且完整命中":found})
    return result


