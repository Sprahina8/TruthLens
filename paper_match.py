from dataclasses import dataclass
from itertools import accumulate
import re

from plagiarism_skill import auto_k, tokenize, fold_width
from paper_upload import CELL_BREAK


@dataclass(slots=True)
class Passage:
    start: int
    stop: int
    source_start: int
    source_stop: int
    length: int


_WIDE = re.compile("[Ａ-Ｚａ-ｚ０-９]")


def normalize(text):
    if _WIDE.search(text):
        text = fold_width(text)
    offsets = [i for i, char in enumerate(text) if char.isalnum()]
    # Preserve per-character casing for dotted I and context-sensitive sigma.
    if "İ" in text or "Σ" in text:
        return "".join(text[i].lower()[0] for i in offsets), offsets
    value = text if len(offsets)==len(text) else "".join(map(text.__getitem__,offsets))
    return value.lower(), offsets


def longest_endings(reference, paper):
    """Yield the longest reference substring ending at each paper character."""
    edges, link, size, end = [{}], [-1], [0], [-1]
    last = 0
    for pos, char in enumerate(reference):
        state = len(edges)
        edges.append({})
        size.append(size[last] + 1)
        end.append(pos)
        link.append(0)
        parent = last
        while parent >= 0 and char not in edges[parent]:
            edges[parent][char] = state
            parent = link[parent]
        if parent >= 0:
            target = edges[parent][char]
            if size[parent] + 1 == size[target]:
                link[state] = target
            else:
                clone = len(edges)
                edges.append(edges[target].copy())
                size.append(size[parent] + 1)
                end.append(end[target])
                link.append(link[target])
                while parent >= 0 and edges[parent].get(char) == target:
                    edges[parent][char] = clone
                    parent = link[parent]
                link[state] = link[target] = clone
        last = state

    state = length = 0
    for char in paper:
        while state and char not in edges[state]:
            state = link[state]
            length = size[state]
        if char in edges[state]:
            state = edges[state][char]
            length += 1
        else:
            length = 0
        yield length, end[state]


def _units(text, by_token):
    if by_token:
        return tokenize(text)
    value, offsets = normalize(text)
    return value, offsets, [i+1 for i in offsets]


def _separate(text, units, barrier):
    """A zero-weight, side-specific unit prevents matches spanning Word cells."""
    if CELL_BREAK not in text:
        return units
    values,starts,ends = units
    tokens,positions,limits = [],[],[]
    for i,item in enumerate(values):
        if i and CELL_BREAK in text[ends[i-1]:starts[i]]:
            tokens.append(barrier)
            positions.append(starts[i])
            limits.append(starts[i])
        tokens.append(item)
        positions.append(starts[i])
        limits.append(ends[i])
    return tokens,positions,limits


def _sequence(text, by_token, paper):
    values, starts, ends = _separate(text, _units(text, by_token), None if paper else False)
    if by_token:
        values = tuple(values)
    elif not isinstance(values, str):
        # Normalized characters are alphanumeric. Distinct sentinels ensure a
        # missing page or table boundary can never match, even on both sides.
        separator = "\x00" if paper else "\x01"
        values = "".join(c or separator for c in values)
    return values, starts, ends


def _linear_matches(reference, paper, k):
    """Linear fallback for highly repetitive inputs with dense matching windows."""
    previous = ref_end = 0
    for stop, (length, end) in enumerate(longest_endings(reference, paper)):
        if previous >= k and length <= previous:
            yield stop-previous, stop, ref_end-previous+1
        previous, ref_end = length, end
    if previous >= k:
        yield len(paper)-previous, len(paper), ref_end-previous+1


def _windows(paper, k):
    index = {}
    for i in range(len(paper)-k+1):
        key=paper[i:i+k]
        first=index.setdefault(key,i)
        if first==i:
            continue
        if isinstance(first,int):
            index[key]=[first,i]
        else:
            first.append(i)
    return index


def _matches(index, paper, reference, k):
    """Find maximal runs, retaining the first source occurrence on equal length."""
    if not index:
        return
    budget = max(512, 3*len(reference))
    best = {}
    for j in range(len(reference)-k+1):
        positions = index.get(reference[j:j+k])
        if positions is None:
            continue
        if isinstance(positions,int):
            positions=(positions,)
        budget -= len(positions)
        if budget < 0:
            yield from _linear_matches(reference, paper, k)
            return
        for i in positions:
            if i and j and paper[i-1] == reference[j-1]:
                continue  # Already extended from the previous window on this diagonal.
            end = i+k
            limit = min(len(paper), i+len(reference)-j)
            while end < limit and paper[end] == reference[j+end-i]:
                end += 1
            budget -= end-i-k
            if budget < 0:
                yield from _linear_matches(reference, paper, k)
                return
            if i not in best or end > best[i][0]:
                best[i] = end, j
    right = 0
    for start in sorted(best):
        stop, source_start = best[start]
        if stop > right:
            yield start, stop, source_start
            right = stop


DETAIL_BUDGET = 50_000


def compare_passages(paper, sources, minimum=13, *, detailed=False, by_token=False, fixed_k=0,
                     evidence_limit=DETAIL_BUDGET, progress=None):
    if by_token:
        tokens = tokenize(paper)
        minimum = fixed_k or auto_k(tokens[0])
        if not fixed_k and len(tokens[0]) < minimum:
            raise ValueError(f"当前正文不足 {minimum} 个词元，请补充正文或切换为逐字匹配。")
        values, offsets, ends = _separate(paper,tokens,None)
        normalized = tuple(values)
    else:
        normalized, offsets, ends = _sequence(paper,False,True)
    if minimum < 1:
        raise ValueError("匹配长度必须为正数。")
    # Build the manuscript index only once per request. No uploaded text is cached.
    index = _windows(normalized, minimum)
    weights = (range(len(normalized)+1) if not by_token and CELL_BREAK not in paper
               else list(accumulate((b-a for a,b in zip(offsets, ends)), initial=0)))
    covered = bytearray(len(normalized))
    findings, per_source = [], []
    remaining = evidence_limit
    for n,(name,text) in enumerate(sources,1):
        reference,positions,ref_ends = _sequence(text,by_token,False)
        limit = remaining if detailed else 100
        samples = []
        count = right = matched = 0
        for a,b,j in _matches(index,normalized,reference,minimum):
            count += 1
            if len(samples) < limit:
                samples.append(Passage(offsets[a],ends[b-1],positions[j],ref_ends[j+b-a-1],b-a))
            left = max(a,right)
            matched += weights[b]-weights[left]
            covered[left:b] = b"\x01"*(b-left)
            right = b
        remaining -= len(samples)
        per_source.append(matched)
        findings.append((name,count,samples))
        if progress:
            progress(n)
    hits = sum(weights[i+1]-weights[i] for i,v in enumerate(covered) if v) if by_token else sum(covered)
    report = (hits,weights[-1],findings)
    if detailed:
        original_mask = bytearray(len(paper))
        for i,offset in enumerate(offsets):
            if covered[i]:
                original_mask[offset:ends[i]] = b"\x01"*(ends[i]-offset)
        return report,original_mask,per_source
    return report
