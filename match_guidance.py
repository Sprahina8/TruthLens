"""Build review locations from measured matches, without changing the scoring mask."""
from bisect import bisect_right
from dataclasses import dataclass
import re
import unicodedata
from itertools import zip_longest

from paper_match import compare_passages
from paper_sections import sections
from plagiarism_skill import bibliography_range, tokenize
from academic_phrases import common_kind, common_evidence

NUMBER = re.compile(r"[+＋−－-]?\d+(?:[,，]\d{3})*(?:[.．]\d+)?[%％‰]?")
METHOD = re.compile(r"研究方法|实验设计|样本选取|抽样|回归分析|实验步骤|methods?", re.I)
_VALUE = re.compile(r"[+-]?\d+(?:\.\d+)?[%‰]?")
_DIGIT = re.compile(r"\d")


def reading_span(text,a,b):
    """Recover boundary numbers for reading only, never for scoring or navigation."""
    for pos in (a,b-1):
        if text[pos].isdigit():
            for match in NUMBER.finditer(text,max(0,pos-32),pos+33):
                if match.start()<=pos<match.end():
                    a,b=min(a,match.start()),max(b,match.end())
                    break
    return a,b


def _values(text, a, b):
    a,b=reading_span(text,a,b)
    raw = unicodedata.normalize("NFKC",text[a:b]).replace("−","-")
    raw = re.sub(r"(?<=\d),(?=\d{3}(?!\d))","",raw)
    return (m[0] for m in _VALUE.finditer(raw))


def numeric_alert(paper, source, match):
    if not _DIGIT.search(paper,match.start,match.stop):
        return ""
    left = _values(paper,match.start,match.stop)
    right = _values(source,match.source_start,match.source_stop)
    for a,b in zip_longest(left,right,fillvalue="未识别"):
        if a != b:
            return (f"数字写法不同，论文为「{a[:30]}」，来源为「{b[:30]}」。"
                    "请核对符号、小数点和单位。文字匹配忽略标点，不能据此确认数值相同。")
    return ""


def suggestion(quote, chapter="", *, table=False, citation="", kind="文字重合"):
    if kind == "表述冲突待核":
        return "核对结论方向", "对照原文中的否定词、比较对象和变化方向。确认样本与条件一致后，再修正结论或说明分歧。"
    if kind == "跨语言重合":
        return "核对译文", "用原文核对术语、数字和限定条件。注明原始文献，逐句翻译时标出引文范围并说明译者。"
    if kind == "近义改写":
        return "区分观点归属", "核对原作者的论点和适用条件，标明出处。另起一句说明自己的推论及依据。"
    if citation == "文献列表":
        return "核对文献条目", "按原刊核实作者、题名、年份和 DOI，检查正文是否引用。保留准确题名，不为减少重合改动书目信息。"
    if citation == "已确认":
        return "保留已核实引文", "保留准确原句和出处，检查引号、页码及参考文献编号。该片段仍计入总重复率。"
    if citation == "部分确认":
        return "区分引文与正文", "仅已确认的引文部分单独扣除。请检查引号外的观点和数据，分别补出依据或说明自己的推导。"
    if citation == "待核实":
        return "核对引文边界", "对照原始文献逐字核查引号内文字、页码和引文编号。确认出处后，在「确认引文」中勾选对应片段。"
    if table:
        return "补充表格来源", "逐项核对列名、单位和统计口径。转载或整理的表格应在表下注明出处，自算数据请注明样本和计算方法。"
    numbers = list(dict.fromkeys(NUMBER.findall(quote)))[:3]
    if numbers:
        values = "、".join(n[:18] for n in numbers)
        return "核对数据出处", f"核对「{values}」对应的样本、时间和单位。引用数据请标明来源和表号，自算结果请写明分母及计算过程。"
    if METHOD.search(chapter+" "+quote):
        return "说明方法差异", "先引用原方法，再写清本研究的样本筛选、关键参数和实际调整。标准术语可以保留。"
    if len(quote) >= 80:
        return "拆分长段论述", "逐句区分已有结论、证据和自己的推论。概括前人结论并就近标注出处，再用本研究的材料说明支持或分歧。"
    return "补充观点出处", "先核实这段话是否沿用他人观点。直接引用请加引号并标出处，概述时说明原作者的结论，再写出自己的判断和依据。"


@dataclass
class Point:
    start: int
    stop: int
    evidence: list  # (source index, exact Passage), never a synthetic combined quotation
    chapter: str
    location: str
    hits: int
    action: str
    advice: str
    citation: str
    common: str = ""

    @property
    def sources(self):
        return list(dict.fromkeys(i for i,_ in self.evidence))


def _groups(findings):
    rows = sorted(((i, m) for i, (_, _, matches) in enumerate(findings) for m in matches),
                  key=lambda item: (item[1].start, -item[1].stop, item[0]))
    group = []
    stop = 0
    for i, m in rows:
        if group and m.start >= stop:
            yield group[0][1].start, stop, group
            group = []
        stop = max(stop, m.stop)
        group.append((i, m))
    if group:
        yield group[0][1].start, stop, group


def review_points(paper, findings, mask, cells=(), candidates=(), confirmed=(), bibliography=None):
    """Group only intersecting manuscript intervals; retain every source's own offsets."""
    chapters, starts = [], []
    for title, start, _ in sections(paper):
        if title != "正文（续）" or not chapters:
            chapters.append(title)
            starts.append(start)
    paragraphs = [m.start() for m in re.finditer(r"(?m)^[^\S\r\n]*[^\s\u2063]", paper)]
    positions = [a for a,_,_ in cells]
    bib_a,bib_b = bibliography if bibliography is not None else bibliography_range(paper)
    cites = bytearray(len(paper))
    for index, c in enumerate(candidates):
        cites[c.start:c.stop] = bytes([2 if index in confirmed else 1]) * (c.stop-c.start)
    points = []
    for a,b,group in _groups(findings):
        chapter = chapters[bisect_right(starts,a)-1]
        first, last = bisect_right(paragraphs,a), bisect_right(paragraphs,b-1)
        where = f"第 {first} 段" if first == last else f"第 {first}–{last} 段"
        i,j = bisect_right(positions,a)-1, bisect_right(positions,b-1)-1
        if i >= 0 and a < cells[i][1]:
            where = cells[i][2]
            if j > i:
                where += " 至 " + cells[j][2]
        hits = sum(mask[a:b])
        verified = sum(mask[k] for k in range(a,b) if cites[k]==2)
        citation = ""
        if bib_a <= a and b <= bib_b:
            citation = "文献列表"
        elif verified:
            citation = "已确认" if verified == hits else "部分确认"
        elif 1 in cites[a:b]:
            citation = "待核实"
        table = where.startswith("表 ")
        common = "" if citation or table else common_kind(paper[a:b])
        if common:
            action = "常见表述，按需核对"
            advice = f"这段属于{common}。可保留规范用语。若沿用他人的具体方法、材料或结论，仍需注明来源。"
        else:
            left,right=reading_span(paper,a,b)
            action, advice = suggestion(paper[left:right], chapter, table=table, citation=citation)
        location = f"{chapter} · {where} · 第 {a+1}–{b} 字"
        points.append(Point(a,b,group,chapter,location,hits,action,advice,citation,common))
    return points


def common_literals(points,paper,sources):
    """Review groups do not overlap. Count each manuscript position only once."""
    rows = []
    for point in points:
        if not point.common:
            continue
        index,match = max(point.evidence,key=lambda pair:pair[1].length)
        name,text = sources[index]
        row = common_evidence(point.common,"文字重合",point.start,paper[point.start:point.stop],
                              name,text[match.source_start:match.source_stop],0,match.source_start)
        row.update(hits=point.hits,stop=point.stop,source_count=len(point.sources))
        rows.append(row)
    return rows


def trial(text, point, sources, token_k):
    """Local comparison against this point's source texts, using the report threshold."""
    if not text.strip() or len(text) > 200_000:
        raise ValueError("请填写试改文字，最多 20 万字符。")
    if token_k and len(tokenize(text)[0]) < token_k:
        raise ValueError(f"试改文字少于 {token_k} 个词元，无法按原规则复检。")
    selected = [sources[i] for i in point.sources]
    (hits,total,_),mask,_ = compare_passages(text,selected,detailed=True,by_token=bool(token_k),
                                             fixed_k=token_k,evidence_limit=0)
    if not token_k and total < 13:
        raise ValueError("试改文字少于 13 个有效字符，无法按原规则复检。")
    return hits,total,mask
