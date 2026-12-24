"""Local adaptation of https://github.com/Zhang-rgb-r/paper-plagiarism-check.
check_plagiarism.py (blob 68bbb6d0462f9cc838858b9f1c77bafa64e8a8b1)
and online_check.py (blob 34d1b7d8dc1bd18b09a3ab8c57862470b94f8e52).
See licenses/paper-plagiarism-check-MIT.txt. No external scripts are executed.
"""
from dataclasses import dataclass
import re

_CJK = (r"[\u3040-\u30ff\u31f0-\u31ff\u3400-\u4dbf\u4e00-\u9fff"
        r"\uf900-\ufaff\uac00-\ud7af]")
_TOKEN = re.compile(_CJK + r"|[0-9A-Za-z\u00c0-\u024f\u0370-\u03ff\u0400-\u04ffＡ-Ｚａ-ｚ０-９]+|[^\W_]")
_CJK_RE = re.compile(_CJK)
_H = r"[^\S\r\n]"
_NUM = r"[一二三四五六七八九十百零〇两\d]+"
_PREFIX = (rf"^{_H}*(?:(?:第{_H}*{_NUM}{_H}*[章节篇]|chapter{_H}+\d+|"
           rf"[(（\[]{_H}*{_NUM}{_H}*[)）\]]|{_NUM}(?:[.．]\d+)*)[.．、:：)]?{_H}*)?")
_TITLE = rf"(?:参{_H}*考{_H}*文{_H}*献|references|bibliography)"
BIB = re.compile(_PREFIX + rf"(?:{_TITLE}|[\[［【〔（(]{_H}*{_TITLE}{_H}*[\]］】〕）)]){_H}*(?:[:：]{_H}*)?\r?$", re.I | re.M)
TAIL = re.compile(_PREFIX + rf"(?:附{_H}*录|致{_H}*谢|后记|appendix|appendices|acknowledg[e]?ments?)"
                  rf"(?:[A-Z]|{_NUM})?(?:[\t 　:：][^\r\n]*)?\r?$", re.I | re.M)
_BODY = re.compile(r"(?im)^[ \t]*(?:摘[ \t]*要|abstract|正文|引言|绪论|第一章[^\n.·…]{0,50}|1[ 、.]+[^\n.·…]{1,50})[ \t]*[:：]?[ \t]*\r?$")
ENTRY = re.compile(r"^[ \t　]*(?:[\[［〔(（【](\d{1,6})[\]］〕)）】]|(\d{1,6})[.．)）、])[ \t　]*", re.M)
_CITE_MARK = re.compile(r"(?:[\[［〔]\s*\d+(?:\s*[-–,，;；]\s*\d+)*\s*[\]］〕]"
                        r"|[（(]\s*(?:\d{1,3}|[^()（）\n]{1,60}?[，, ]\s*(?:19|20)\d\d[a-z]?)[）)])")
_QUOTE = re.compile(r'“[^“”]{8,}”|"[^"]{8,}"|「[^「」]{8,}」|『[^『』]{8,}』')
_BREAK = re.compile(r"\u2063|\r?\n[^\S\r\n]*\r?\n|^[ \t]*第[一二三四五六七八九十百\d]+[章节篇][^\r\n]{0,70}\r?$", re.M)
DOI = re.compile(r"\b10\.\d{4,9}/[-._;()/:A-Z0-9]+\b", re.I)
FUZZY_THRESHOLD = 0.35

# Keep original offsets and mathematical distinctions such as x² versus x2.
_WIDTH = {ord(c)+0xfee0: c for c in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"}


def fold_width(text):
    return text.translate(_WIDTH)


def tokenize(text):
    """Preserve offsets into the original even for width/case normalization."""
    values, starts, ends = [], [], []
    for match in _TOKEN.finditer(text):
        values.append(fold_width(match[0]).casefold())
        starts.append(match.start())
        ends.append(match.end())
    return values, starts, ends


def auto_k(tokens):
    cjk = sum(bool(_CJK_RE.fullmatch(t)) for t in tokens)
    return 13 if not tokens or cjk / len(tokens) >= 0.30 else 6


def body_start(text):
    front = re.search(r"(?im)^[ \t]*(?:目录|封面|学号[：:].*|contents)[ \t]*\r?$", text[:3000])
    if front and (body := _BODY.search(text, front.end())):
        return body.start()
    return 0


def bibliography_bounds(text):
    """Heading start, entries start, exclusive end, all in the original manuscript."""
    heading = next(reversed(list(BIB.finditer(text, body_start(text)))), None)
    if not heading:
        return (len(text),) * 3
    after = TAIL.search(text, heading.end())
    return heading.start(), heading.end(), after.start() if after else len(text)


def bibliography_span(text):
    return bibliography_bounds(text)[1:]


def bibliography_range(text):
    start, _, end = bibliography_bounds(text)
    return start, end


def reference_rows(text):
    start, stop = bibliography_span(text)
    block = text[start:stop].strip()
    entries = list(ENTRY.finditer(block))
    if not entries:
        return [(None,line.strip()) for line in block.splitlines() if line.strip()]
    return [(int(m[1] or m[2]),block[m.end():entries[i+1].start() if i+1<len(entries) else len(block)].strip())
            for i,m in enumerate(entries)]


def bibliography_entries(text):
    return [entry for _,entry in reference_rows(text) if entry]


@dataclass(frozen=True)
class Citation:
    start: int
    stop: int
    hits: int
    reason: str


def _citation_blocks(text, left, right):
    for boundary in _BREAK.finditer(text, left, right):
        yield left, boundary.start()
        left = boundary.end()
    yield left, right


def citation_matches(text, mask, bibliography=None):
    """Work in original coordinates. Soft wraps are transparent, missing pages are not."""
    start, stop = bibliography if bibliography is not None else bibliography_range(text)
    bib_hits = sum(mask[start:stop])
    candidates = []
    quoted = bytearray(len(text))
    for left, right in ((0, start), (stop, len(text))):
        for lo, hi in _citation_blocks(text, left, right):
            for m in _QUOTE.finditer(text, lo, hi):
                a, b = m.start()+1, m.end()-1
                hits = sum(mask[a:b])
                if hits:
                    candidates.append(Citation(a, b, hits, "引号"))
                    quoted[m.start():m.end()] = b"\x01" * (b-a+2)
            # A marker can only claim the immediately preceding, still unclaimed run.
            last = lo
            for m in _CITE_MARK.finditer(text, lo, hi):
                b = m.start()
                if quoted[b]:
                    continue
                while b > last and (text[b-1].isspace() or text[b-1] in "。.,，;；"):
                    b -= 1
                # A numbered list item on a fresh line is not a trailing citation.
                if "\n" in text[b:m.start()] and re.match(r"[ \t　]*\w",text[m.end():min(hi,m.end()+80)]):
                    last = m.end()
                    continue
                a = b
                while a > last and not quoted[a-1] and text[a-1] not in "。！？!?；;":
                    if text[a-1].isalnum() and not mask[a-1]:
                        break
                    a -= 1
                while a < b and not mask[a]:
                    a += 1
                hits = sum(mask[a:b])
                if hits:
                    candidates.append(Citation(a, b, hits, "引文标记"))
                last = m.end()
    return bib_hits, sorted(candidates, key=lambda c:c.start)


def trigrams(s):
    return {s[i:i+3] for i in range(len(s)-2)}


def fuzzy_score(left, right):
    shared = len(left & right)
    return shared / max(1, len(left) + len(right) - shared)


_STOP = set("""the and for with that this from are was were have has had not but our can
which into such their than also these those its his her them based using results show
conclusion propose proposed abstract""".split())


def keywords(sentence):
    latin = [w.lower() for w in re.findall(r"[A-Za-z]{3,}", sentence) if w.lower() not in _STOP]
    cjk = re.findall(r"[\u4e00-\u9fff]{2,}", sentence)
    out = ["".join(cjk)[:14]] if cjk else []
    return out + sorted(dict.fromkeys(latin), key=len, reverse=True)[:6]


def extra_queries(paper):
    """Bound extra requests and disclose exactly which terms were used in scope notes."""
    seen = set()
    for entry in bibliography_entries(paper):
        doi = DOI.search(entry)
        query = doi[0] if doi else " ".join(entry.split())[:150]
        if len(query) >= 8 and query.lower() not in seen:
            seen.add(query.lower())
            yield "Crossref", query
        if len(seen) >= 3:
            break
    body = paper[:bibliography_span(paper)[0]]
    terms = []
    for sentence in re.split(r"[。！？!?；;\n]|\.(?=\s|$)", body):
        if sum(c.isalnum() for c in sentence) < 15:
            continue
        query = " ".join(keywords(sentence))[:100]
        if len(query) >= 6:
            terms.append(query)
    terms = list(dict.fromkeys(terms))
    if terms:
        for i in sorted({0, len(terms)//2, len(terms)-1}):
            yield "OpenAlex", terms[i]
