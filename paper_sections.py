"""Original character offsets are preserved throughout matching and review."""
import re

from paper_match import normalize, compare_passages
from paper_upload import CELL_BREAK
from plagiarism_skill import BIB, TAIL, bibliography_range, body_start

HEADING = re.compile(r"^(?:第[一二三四五六七八九十百\d]+[章节篇]|\d+(?:\.\d+)*[、.\s]+\S|摘\s*要$|引言$|绪论$|研究方法$|结果$|结论$|讨论$|文献综述$|参考文献$|abstract$|references$|introduction$|conclusions?$|methods?$|results?$|附录|致谢)",re.I)


def sections(text):
    start = offset = 0
    title = "正文"
    for line in text.splitlines(keepends=True):
        heading = line.strip()
        if len(heading) <= 80 and (HEADING.match(heading) or BIB.fullmatch(heading) or TAIL.fullmatch(heading)):
            if offset > start:
                yield title,start,offset
            title,start = heading,offset
        elif offset-start >= 1800:
            yield title,start,offset
            title,start = "正文（续）",offset
        offset += len(line)
    if start < len(text):
        yield title,start,len(text)


def body_ranges(text, include_tail=False, bibliography=None):
    excluded = []
    first = body_start(text)
    if first:
        excluded.append((0,first,"封面或目录"))
    start,stop = bibliography if bibliography is not None else bibliography_range(text)
    if start < stop:
        excluded.append((start,stop,"参考文献"))
    if not include_tail and (tail := TAIL.search(text,first)):
        excluded.append((tail.start(),len(text),"附录或致谢及其后内容"))
    ranges, notes, pos = [], [], 0
    for a,b,why in sorted(excluded):
        if a>pos:
            ranges.append((pos,a))
        if b>pos:
            notes.append(f"{why}（第 {max(pos,a)+1}–{b} 字）")
        pos=max(pos,b)
    if pos<len(text):
        ranges.append((pos,len(text)))
    return ranges,notes


def regions(text, include_tail=False):
    """Physical wraps and paragraphs may join, missing pages/cells and chapters may not."""
    for start,end in body_ranges(text,include_tail)[0]:
        cursor = start
        for line in re.compile(r"[^\r\n]+").finditer(text,start,end):
            value = line[0].strip()
            # A numbered table row or a wrapped numeric statement is not a chapter.
            heading = HEADING.match(value) and not (
                value[:1].isdigit() and (len(value)>44 or re.search(r"[,，。；;％%！？]|[［\[]\d",value))
            )
            if value == "\u2063" or (len(value)<=80 and (
                BIB.fullmatch(value) or TAIL.fullmatch(value) or heading
            )):
                if cursor < line.start():
                    yield cursor,line.start()
                cursor = line.end()
        if cursor < end:
            yield cursor,end


def body_stats(paper,sources,mask,token_k=0,include_tail=False,bibliography=None):
    ranges,notes=body_ranges(paper,include_tail,bibliography)
    hits=total=0
    for a,b in ranges:
        text=paper[a:b]
        total+=sum(c.isalnum() for c in text)
        if not notes:
            hits+=sum(mask[a:b])
        else:
            # Re-match to avoid hits straddling an excluded boundary.
            hits+=compare_passages(text,sources,by_token=bool(token_k),fixed_k=token_k)[0]
    return dict(hits=hits,total=total,excluded=notes)


def internal_matches(text, minimum=13, include_tail=False):
    """Repeated non-overlapping windows, counting later occurrences only."""
    first={}
    samples=[]
    hits=0
    for left,right in body_ranges(text,include_tail)[0]:
        for block in text[left:right].split(CELL_BREAK):
            s,offset=normalize(block)
            last=-1
            for i in range(len(s)-minimum+1):
                key=s[i:i+minimum]
                a,b=left+offset[i],left+offset[i+minimum-1]+1
                start,end=first.setdefault(key,(a,b))
                if end>a:
                    continue
                if i>=last and len(samples)<40:
                    samples.append((start,a,text[a:b]))
                hits+=i+minimum-max(i,last)
                last=i+minimum
            left+=len(block)+len(CELL_BREAK)
    return hits,samples


def chapter_queries(paper,limit=6):
    """Diversify a bounded search across the paper, including later chapters."""
    queries=[]
    for left,right in body_ranges(paper)[0]:
        text=paper[left:right]
        for title,start,end in sections(text):
            block=text[start:end]
            if len(block.strip())<13:
                continue
            words=re.findall(r"[a-zA-Z]{4,}|[\u3400-\u9fff]{2,}",block)
            phrases=[w[:12] for w in words if w.lower() not in ('with','that','this','from','study','abstract','results')]
            if phrases:
                q=" ".join(dict.fromkeys(phrases[:5]))[:80]
                if q not in queries:
                    queries.append(q)
    if limit<=1:
        return queries[:max(0,limit)]
    if len(queries)<=limit:
        return queries
    return [queries[round(i*(len(queries)-1)/(limit-1))] for i in range(limit)]


def shingles(text):
    s=normalize(text)[0]
    return {s[i:i+4] for i in range(len(s)-3)}


def ranked(records, paper_grams):
    def relevance(record):
        sample=(record.title+' '+(record.full_text or record.abstract or '')[:6000])
        grams=shingles(sample)
        return len(grams & paper_grams)/max(1,len(grams))**0.5
    return sorted(records,key=relevance,reverse=True)
