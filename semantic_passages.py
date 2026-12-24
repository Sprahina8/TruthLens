"""Contiguous evidence spans. All offsets refer to the unmodified input."""
from bisect import bisect_right
import re
import unicodedata

from paper_sections import body_ranges, sections
from passage_alignment import bridges

MIN_CHARS = 12
HAN = re.compile(r"[\u3400-\u9fff]")
LATIN = re.compile(r"[A-Za-zＡ-Ｚａ-ｚ]+")
END = re.compile(r"[。！？!?]+[”’」』]*|\.(?=\s|$)")
CLAUSE = re.compile(r"[，；;,：:]\s*|\s+")
BRACKET = re.compile(r"^[【\[][\u3400-\u9fff/]{2,12}[】\]]\s*")


def language(text):
    """Choose the dominant script, tolerating terms such as AI in Chinese."""
    han=len(HAN.findall(text))
    words=len(LATIN.findall(text))
    if re.search(r"[\u3040-\u30ff\uac00-\ud7af]",text):
        return "其他"
    if han and han>=words:
        return "中文"
    return "英文" if words else "其他"


def direction(left,right):
    if {left,right}=={"中文","英文"}:
        return "英译中" if left=="中文" else "中译英"
    return "跨语言" if left!=right else left


def _units(line):
    """Join short sentence fragments only within the same input line."""
    start=previous=count=0
    for match in END.finditer(line):
        end=match.end()
        count+=sum(c.isalnum() for c in line[previous:end])
        previous=end
        if count>=MIN_CHARS:
            yield start,end
            start=end
            count=0
    if start<len(line):
        yield start,len(line)


def _windows(raw,tokenizer):
    # Look ahead a bounded amount even for unpunctuated 200k-character lines.
    # The tokenizer includes both special tokens in its 128-token limit.
    pos=0
    while pos<len(raw):
        part=raw[pos:pos+640]
        enc=tokenizer.encode(part)
        if not enc.overflowing and pos+len(part)==len(raw):
            yield pos,part
            return
        spans=[(a,b) for a,b in enc.offsets if b>a]
        end=spans[-1][1] if spans else len(part)
        # Prefer a complete clause. Otherwise overlap the windows so that
        # a claim straddling the token boundary can still have context.
        cuts=[m.end() for m in CLAUSE.finditer(part, int(end*.60),end)]
        if cuts and not enc.overflowing:
            end=cuts[-1]
        elif cuts and any(c in part[cuts[-1]-2:cuts[-1]] for c in "，；;,：:"):
            end=cuts[-1]
        piece=part[:end]
        # A subword cut can retokenize differently at the end of a string.
        while len(piece)>1 and tokenizer.encode(piece).overflowing:
            piece=piece[:-1]
        yield pos,piece
        step=len(piece)
        if not cuts and len(spans)>24:
            step=min(step,spans[-24][0])
        pos+=max(1,step)


def _single_passages(text,tokenizer,include_tail=False,*,source=False):
    for left,right in body_ranges(text,include_tail)[0]:
        for line in re.finditer(r"[^\r\n]+",text[left:right]):
            value=line[0]
            base=left+line.start()
            if sum(c.isalnum() for c in value)<MIN_CHARS:
                continue
            chunks=list(_units(value))
            if len(chunks)>1 and sum(c.isalnum() for c in value[chunks[-1][0]:])<MIN_CHARS:
                chunks[-2:]=[(chunks[-2][0],len(value))]
            for a,b in chunks:
                raw=value[a:b]
                if source:
                    prefix=BRACKET.match(raw)
                    if prefix and sum(c.isalnum() for c in raw[prefix.end():])>=MIN_CHARS:
                        a+=prefix.end()
                        raw=value[a:b]
                for k,part in _windows(raw,tokenizer):
                    start=base+a+k+len(part)-len(part.lstrip())
                    part=part.strip()
                    if not part:
                        continue
                    yield start,part
                    if source and len(part)>=60:
                        for m in re.finditer(r"[^，；]+",part):
                            clause=m[0].strip()
                            if len(clause)>=24 and clause!=part and HAN.search(clause):
                                yield start+m.start()+len(m[0])-len(m[0].lstrip()),clause


def passages(text,tokenizer,include_tail=False,*,source=False):
    from heapq import merge
    def wrapped():
        for base,raw in bridges(text,include_tail):
            for k,part in _windows(raw,tokenizer):
                if ("\n" in part.strip() or "\r" in part.strip()) and sum(c.isalnum() for c in part)>=MIN_CHARS:
                    yield base+k,part
    yield from merge(_single_passages(text,tokenizer,include_tail,source=source),
                     wrapped(),key=lambda r:r[0])


def chapter_map(text,targets,include_tail):
    """Count covered alphanumeric positions once, even in overlapping windows."""
    coverage=bytearray(len(text))
    for start,s in targets:
        coverage[start:start+len(s)]=b"\1"*len(s)
    rows=[]
    for left,right in body_ranges(text,include_tail)[0]:
        for title,a,b in sections(text[left:right]):
            start=left+a
            total=sum(c.isalnum() for c in text[start:left+b])
            covered=sum(coverage[i] for i in range(start,left+b) if text[i].isalnum())
            if title=="正文（续）" and rows:
                rows[-1]["total"]+=total
                rows[-1]["covered"]+=covered
            else:
                rows.append(dict(title=title,start=start,total=total,covered=covered,segments=0))
    starts=[row["start"] for row in rows]
    positions=[]
    for start,_ in targets:
        idx=bisect_right(starts,start)-1
        rows[idx]["segments"]+=1
        positions.append(idx)
    return rows,positions


UP=re.compile(r"增加|提高|增大|上升|增长|升高|改善|\b(?:increas\w*|rose|rising|higher|improv\w*|grew)\b",re.I)
DOWN=re.compile(r"下降|降低|减少|减小|下滑|下跌|\b(?:decreas\w*|fell|lower|declin\w*|reduc\w*|dropped)\b",re.I)


def trend(text):
    return int(bool(UP.search(text)))-int(bool(DOWN.search(text)))


def neutral_claim(text,sign):
    return (UP if sign>0 else DOWN).sub(lambda m:"changed" if m[0].isascii() else "变化",text)


def conflicts(a,b):
    """Evidence safeguards shared by offline matching and optional online review."""
    def canonical(t):
        t=unicodedata.normalize("NFKC",t).casefold()
        t=re.sub(r"\[\s*\d+(?:[-,，\s]+\d+)*\s*\]","",t)
        t=re.sub(r"(?<=\d),(?=\d{3}(?!\d))","",t)
        t=re.sub(r"([一二三四五六七八九])成",lambda m:f"{'零一二三四五六七八九'.index(m[1])*10}%",t)
        return re.sub(r"(?<=\d)\s*(?:%|percent\b)","%",t)
    def numbers(t):
        return re.findall(r"\d+(?:\.\d+)?%?",t)
    def negative(t):
        return bool(re.search(r"并非|未能|没有|不能|未发现|无[人法需]|不显著|不支持|不存在|未达到|未提高|不会|未显著|并未|未见|无显著|不具有|\b(?:not(?! only)|no|never|without|cannot|neither)\b|n['’]t\b",t))
    def groups(t):
        labels={"实验组":"E","试验组":"E","experimental group":"E","对照组":"C","control group":"C",
                "治疗组":"T","treatment group":"T","干预组":"I","intervention group":"I",
                "观察组":"O","安慰剂组":"P","placebo group":"P"}
        return [labels[g] for g in re.findall("|".join(labels),t)]
    a,b=canonical(a),canonical(b)
    x,y=numbers(a),numbers(b)
    if x and y and x!=y:
        return "数字不同"
    ga,gb=groups(a),groups(b)
    if len(ga)>1 and ga!=gb and sorted(ga)==sorted(gb):
        return "分组顺序发生变化"
    if negative(a)!=negative(b):
        return "否定表述不同"
    if trend(a)*trend(b)==-1:
        return "变化方向相反"
    return ""
