"""Local, refreshable index of public Chinese issue abstracts, never full articles."""
from collections import Counter
from functools import lru_cache
from html import unescape
from pathlib import Path
import argparse
import gzip
import json
import os
import re
import time
import threading
import numpy as np
from urllib.request import Request,urlopen
from source_identity import canonical_doi, fold, text_key
import openalex_zh

JOURNALS={
    # host, volume in 2025
    "地理学报":("www.geog.com.cn",80),
    "地理科学进展":("www.progressingeography.com",44),
    "图书情报工作":("www.lis.ac.cn",69),
    "科技进步与对策":("www.kjjb.org",42),
    "地理研究":("www.dlyj.ac.cn",44),
    "自然资源学报":("www.jnr.ac.cn",40),
    "地球信息科学学报":("www.dqxxkx.cn",27),
    "心理学报":("journal.psych.ac.cn/xlxb",57),
    "心理科学进展":("journal.psych.ac.cn/xlkxjz",33),
    "计算机科学":("www.jsjkx.com",52),
    "中国管理科学":("www.zgglkx.com",33),
    "生态学杂志":("www.cje.net.cn",44),
    "应用生态学报":("www.cjae.net",36),
    "生物多样性":("www.biodiversity-science.net",33),
    "植物生态学报":("www.plant-ecology.com",49),
    "北京大学学报（自然科学版）":("xbna.pku.edu.cn",61),
    "数据分析与知识发现":("manu44.magtech.com.cn/Jwk_infotech_wk3",9),
}
INDEX=Path(__file__).resolve().parent/".journal-cache"
PROVIDER="中文期刊公开摘要"


def plain(raw):
    return " ".join(unescape(re.sub(r"<[^>]+>","",raw)).split())


def parse_issue(page):
    entries={}
    # Older journal templates attach the abstract to an article's numeric ID.
    # Split at the next article so a missing abstract cannot inherit its neighbour.
    if 'class="j-title-1"' not in page:
        anchors=list(re.finditer(
            r'<a\b[^>]*href="[^"]*/CN/(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)"[^>]*>(.*?)</a>',
            page,re.I|re.S))
        for i,anchor in enumerate(anchors):
            title=plain(anchor[2])
            if not 4<=len(title)<=240 or not re.search("[一-鿿]",title):
                continue
            block=page[anchor.end():anchors[i+1].start() if i+1<len(anchors) else len(page)]
            body=re.search(r'<div\s+id="Abstract(\d+)"[^>]*>(.*?)</div>',block,re.S|re.I)
            if not body or ("getElementById('Abstract" in block and
                            f"getElementById('Abstract{body[1]}')" not in block):
                continue
            text=plain(body[2])
            if 45<=len(text)<=8000 and re.search("[一-鿿]",text):
                entries[anchor[1].casefold()]=(title,text)
        return entries
    for block in page.split('class="j-title-1"')[1:]:
        title=re.search(r'<a\b[^>]*>(.*?)</a>',block,re.S)
        doi=re.search(r'class="j-doi"[^>]*href="https?://doi\.org/(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)"',block)
        body=re.search(r'<div class="j-abstract"[^>]*>(.*?)</div>',block,re.S)
        if not title or not doi or not body:
            continue
        text=plain(body[1])
        if plain(title[1]) and 45<=len(text)<=8000 and re.search("[一-鿿]", text):
            entries[doi[1].casefold()]=(plain(title[1]),text)
    return entries


def issue_url(journal,year,issue):
    host,volume=JOURNALS[journal]
    return f"https://{host}/CN/Y{year}/V{volume+year-2025}/I{issue}"


def index_issue(journal,year,issue,content):
    entries=parse_issue(content)
    if not entries:
        raise ValueError("没有可用的公开摘要")
    INDEX.mkdir(exist_ok=True)
    path=INDEX/f"{journal}-{year}-{issue:02d}.json.gz"
    tmp=path.with_suffix(".part")
    tmp.write_bytes(gzip.compress(json.dumps([journal,year,issue,entries],ensure_ascii=False).encode()))
    os.replace(tmp,path)
    return len(entries)


@lru_cache(maxsize=1)
def _load(stamp):
    rows={}
    stats=Counter()
    for p in sorted(INDEX.glob("*.json.gz")):
        try:
            journal,year,issue,entries=json.loads(gzip.decompress(p.read_bytes()))
            if journal not in JOURNALS:
                continue
            for doi,(title,abstract) in entries.items():
                key = canonical_doi(doi) or doi
                if key not in rows or len(abstract) > len(rows[key][-1]):
                    rows[key]=(journal,year,issue,title,abstract)
            stats[journal]+=1
        except (OSError,EOFError,ValueError,AttributeError,TypeError):
            continue
    # Keep native issue records when both collections carry the same work.
    path = INDEX/openalex_zh.FILENAME
    if path.is_file():
        seen = {text_key(row[-1]) for row in rows.values()}
        for item in openalex_zh.read(path):
            doi = item["doi"]
            if doi in rows or item["digest"] in seen:
                continue
            journal = item["journal"]
            # Zero marks a single record. Never infer that a complete issue is indexed.
            title = f'{item["title"]} · {item["authors"]}'
            rows[doi] = (journal, item["year"], 0, title, item["abstract"])
            stats.setdefault(journal, 0)
            seen.add(item["digest"])
    return rows,stats


def inventory():
    return _load(index_stamp())


def index_stamp():
    path = INDEX/openalex_zh.FILENAME
    return (str(INDEX),INDEX.stat().st_mtime_ns if INDEX.exists() else 0,
            path.stat().st_mtime_ns if path.is_file() else 0)


def article_label(journal, year, issue, title):
    if not issue:
        return f"{title} · {journal} {year} 年 · OpenAlex 中文摘要（CC BY，文本已整理）"
    return f"{title} · {journal} {year} 年第 {issue} 期"


def issue_ranges(issues):
    ordered=sorted(issues)
    spans=[]
    for i in ordered:
        if spans and i==spans[-1][1]+1:
            spans[-1][1]=i
        else:
            spans.append([i,i])
    return "、".join(str(a) if a==b else f"{a}–{b}" for a,b in spans)


def coverage():
    rows,issues=inventory()
    counts=Counter(r[0] for r in rows.values())
    by_year={}
    extra=Counter()
    for j,y,i,_,_ in rows.values():
        if i:
            by_year.setdefault(j,{}).setdefault(y,set()).add(i)
        else:
            extra[j]+=1
    return [{"期刊":j,"已索引期数":issues[j],"去重摘要":n,
             "OpenAlex 补充":extra[j],
             "收录年份与期号":" · ".join(f"{y} 年 {issue_ranges(nums)} 期" for y,nums in sorted(by_year.get(j,{}).items())) or "按篇收录"}
            for j,n in counts.most_common()]


@lru_cache(maxsize=1)
def _search_index(stamp):
    # Hashed bigram bitmaps only rule out impossible matches. Verify each
    # substring below, so collisions cannot change scores or results.
    rows,_=_load(stamp)
    # A byte holds eight documents. Mark their adjacent character pairs in
    # place instead of reallocating a corpus-sized Python integer per pair.
    bits=np.zeros((32768,(len(rows)+7)//8),dtype=np.uint8)
    docs=[]
    for doi,(_,_,_,title,abstract) in rows.items():
        text=fold(title+abstract)
        chars=np.frombuffer(text.encode("utf-32-le"),dtype="<u4")
        indices=(chars[:-1]*257+chars[1:]) & 32767
        byte,bit=divmod(len(docs),8)
        # Repeated indices in one document all set the same bit.
        bits[indices,byte] |= 1<<bit
        docs.append((doi,fold(title),text))
    return bits,docs


_keyword_lock = threading.Lock()


def prepare_keywords(stamp):
    with _keyword_lock:
        return _search_index(stamp)


def candidates(stamp,terms,grams):
    bits,docs=prepare_keywords(stamp)
    remaining=once=0
    def postings(a,b):
        return int.from_bytes(bits[(ord(a)*257+ord(b)) & 32767],"little")
    for word in set(terms).union(grams):
        if len(word)<2:
            continue
        possible=postings(word[0],word[1])
        for i in range(1,len(word)-1):
            possible &= postings(word[i],word[i+1])
            if not possible:
                break
        if word in terms:
            remaining |= possible
        if word in grams:
            remaining |= once & possible
            once |= possible
    while remaining:
        bit=remaining & -remaining
        yield docs[bit.bit_length()-1]
        remaining ^= bit


def search(keywords,limit=12, *, journal_name=""):
    stamp=index_stamp()
    rows,_=_load(stamp)
    if not rows:
        raise ValueError("尚未建立中文期刊摘要索引")
    doi_query=canonical_doi(keywords)
    q=doi_query or fold(keywords)
    terms=list(dict.fromkeys(re.findall(r"[一-鿿]{2,}|[a-z0-9-]{3,}",q)))[:20]
    if not q and journal_name:
        matches=[(row[1],doi) for doi,row in rows.items() if row[0]==journal_name]
    elif doi_query:
        matches=[(1,q)] if q in rows else []
    else:
        grams={t[i:i+3] for t in terms if "一"<=t[0]<="鿿" for i in range(len(t)-2)}
        matches=[]
        for doi,title,text in candidates(stamp,terms,grams):
            if journal_name and rows[doi][0] != journal_name:
                continue
            exact=sum(min(12,len(t))*(3 if t in title else 1) for t in terms if t in text)
            common=sum(g in text for g in grams)
            if exact or common>=2:
                matches.append((exact+common*2+(120 if q in title else 0),doi))
    for _,doi in sorted(matches,reverse=True)[:limit]:
        journal,year,issue,title,text=rows[doi]
        if journal_name and journal!=journal_name:
            continue
        yield doi,article_label(journal,year,issue,title),"https://doi.org/"+doi,text,doi


def refresh(journal,year,issues):
    for i in issues:
        if (INDEX/f"{journal}-{year}-{i:02d}.json.gz").exists():
            continue
        try:
            request=Request(issue_url(journal,year,i),headers={"User-Agent":"TruthLens/1.0"})
            with urlopen(request,timeout=12) as res:
                page=res.read(2_000_001)
            if len(page)>2_000_000:
                raise ValueError("目录过大")
            print(journal,year,i,index_issue(journal,year,i,page.decode("utf-8")),flush=True)
        except (ValueError,OSError) as err:
            print(journal,year,i,str(err),flush=True)
            if getattr(err,"code",None) in (403,429):
                break
        time.sleep(1.5)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("journal",choices=list(JOURNALS))
    parser.add_argument("year",type=int)
    parser.add_argument("issues",nargs="+",type=int,choices=range(1,25))
    args=parser.parse_args()
    refresh(args.journal,args.year,args.issues)
