"""Local review of close wording and references.

DOI and risk-marker screening adapted from 1anj/academic-integrity-skill,
scripts/citation_integrity_check.py at 135073a3afa614c95f6b329d3dc75b26c6046e74.
See licenses/academic-integrity-skill-MIT.txt. Trigram matching uses plagiarism_skill.
"""
import re
from collections import Counter, defaultdict

from paper_match import normalize
from passage_alignment import Alignment, bridges
from academic_phrases import common_kind, common_evidence
from semantic_passages import conflicts
from plagiarism_skill import DOI, FUZZY_THRESHOLD, bibliography_entries, bibliography_range, trigrams


MARKER = re.compile(r"\b(retracted|retraction|withdrawn|expression of concern|corrigendum|erratum)\b|撤稿|撤回声明|更正声明", re.I)


def reference_notes(paper):
    seen, notes = {}, []
    for index, entry in enumerate(bibliography_entries(paper),1):
        for doi in set(d.lower() for d in DOI.findall(entry)):
            if doi in seen:
                notes.append(f"参考条目 {seen[doi]} 与 {index} 含同一 DOI：{doi}。请核对是否重复列出。")
            else:
                seen[doi] = index
        marker = MARKER.search(entry)
        if marker:
            notes.append(f"参考条目 {index} 出现「{marker[0]}」。请查看出版方记录确认其含义。")
    return notes


def sentence_spans(text):
    """Keep real offsets, including duplicate sentences after the bibliography."""
    start, stop = bibliography_range(text)
    for left, right in ((0,start),(stop,len(text))):
        for m in _SENTENCE.finditer(text,left,right):
            raw=m[0].strip()
            if raw:
                yield m.start()+len(m[0])-len(m[0].lstrip()),raw


_SENTENCE = re.compile(r"[^。！？!?；;\n]+?(?:[。！？!?；;\n]|\.(?=\s|$)|$)")


def sentences(text):
    for _,raw in sentence_spans(text):
        if len(raw) < 20:
            continue
        value, _ = normalize(raw)
        if 20 <= len(value) <= 500:
            yield raw, value, trigrams(value)


def wording_spans(text):
    """The same original-coordinate spans drive both review and report highlighting."""
    for pos,raw in sentence_spans(text):
        yield pos,raw
        if len(raw)<90 or not re.search(r"[\u3400-\u9fff]",raw):
            continue
        # A pasted fragment can span a heading in its source. Also try shorter
        # subranges, without crossing that heading or inventing a continuous match.
        value,offsets = normalize(raw)
        if len(value)>=90:
            for a in range(0,len(value)-34,40):
                left,right = offsets[a],offsets[min(len(value),a+56)-1]+1
                yield pos+left,raw[left:right]
    yield from bridges(text)


def review(paper, sources, *, progress=None, common=None):
    """Use exact shared trigram counts. No common-gram or first-four exclusion."""
    targets = {}
    index = defaultdict(list)
    locations = {}
    for pos,raw in wording_spans(paper):
        if raw in targets or len(raw)<20:
            continue
        value = normalize(raw)[0]
        if not 20<=len(value)<=500:
            continue
        grams = trigrams(value)
        i = len(targets)
        targets[raw] = (raw, value, len(grams))
        locations[raw] = pos
        for gram in grams:
            index[gram].append(i)
    rows = list(targets.values())
    kinds = [common_kind(raw) for raw,_,_ in rows]
    low = {}
    alignment = Alignment([value for _,value,_ in rows])
    top = []
    if rows:
        for n,(name,text) in enumerate(sources,1):
            best = {}
            seen = set()
            for other,normalized,grams in sentences(text):
                if normalized in seen:
                    continue
                seen.add(normalized)
                shared = Counter(i for g in grams for i in index.get(g, ()))
                for i,count in shared.items():
                    raw,value,size = rows[i]
                    score = count / (size + len(grams) - count)
                    if score < FUZZY_THRESHOLD or (i in best and score <= best[i][-1]):
                        continue
                    if value in normalized or normalized in value:
                        continue
                    best[i] = name,raw,other,score
            for i,_,other,score in alignment.matches(text):
                if i not in best or score>best[i][-1]:
                    best[i] = name,rows[i][0],other,score
            for i in list(best):
                if not kinds[i]:
                    continue
                _,raw,other,score = best[i]
                if not conflicts(raw,other):
                    if common is not None and (i not in low or score>low[i]["score"]):
                        low[i] = common_evidence(kinds[i],"措辞",locations[raw],raw,name,other,score)
                    del best[i]
            if best:
                # Prefer a longer verified quote over a nested probe of the same text.
                kept = []
                for row in sorted(best.values(),key=lambda r:-len(r[1])):
                    if not any(row[1] in prev[1] and row[2] in prev[2] for prev in kept):
                        kept.append(row)
                    if len(kept)>=60:
                        kept.sort(key=lambda r:-r[-1])
                        del kept[30:]
                top.extend(kept)
                top.sort(key=lambda item:-item[-1])
                del top[30:]
            if progress:
                progress(n)
    if common is not None:
        common.extend(low.values())
    return top,reference_notes(paper)
