"""Compare explicit sample sizes and pass rates across named manuscript sections."""
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
import re


TITLE = re.compile(
    r"^(?:(?:第[一二三四五六七八九十\d]+章|\d+(?:\.\d+)*[、.]?)\s*)?"
    r"(摘要|研究方法|材料与方法|方法|实验结果与分析|结果与分析|研究结果|实验结果|结果|讨论|结论)"
    r"(?:\s*[：:]\s*(.*)|\s*$)"
)
OTHER_HEADING = re.compile(r"^(?:参考文献|引言|背景|附录|致谢|关键词|references|abstract|第[一二三四五六七八九十\d]+章|\d+(?:\.\d+)*[、.\s]+\D)", re.I)
SENTENCE = re.compile(r"[^。！？；;\n]+[。！？；;]?")
SCOPE = r"(?:(?:本次|本项|本研究|本次研究|本次测试|本次实验|本试验|本实验|本次调查)\s*)?(?P<group>实验组|对照组|观察组|干预组|总体|全体受试者)?\s*"
RATE = re.compile(SCOPE + r"(?:的)?\s*(?:总体|总)?通过率\s*(?:为|是|达|[：:])?\s*(?P<rate>\d{1,3}(?:\.\d{1,6})?)\s*[%％]")
COUNT = re.compile(SCOPE + r"(?:共计|共有|共)?\s*(?P<stage>招募|最终纳入|纳入|入组|样本量)\s*(?:了|为|是|共计|共|[：:])?\s*(?P<count>\d{1,9})\s*(?:人|名(?:受试者|参与者|学生)|例)?")
GROUP_SIZE = re.compile(r"(?P<group>实验组|对照组|观察组|干预组)\s*(?:共有|包含|有|共|为)?\s*(?P<count>\d{1,9})\s*(?:人|例)")
PASS_COUNTS = re.compile(SCOPE + r"(?:共有|共|有)?\s*(?P<total>\d{1,9})\s*人(?:参加(?:测试|考试|实验)?|中)\s*[,，]\s*(?:其中)?\s*(?:有)?\s*(?P<passed>\d{1,9})\s*人通过(?:\s*[,，]\s*(?:因此|据此)?通过率(?:为|是)?\s*(?P<reported>\d{1,3}(?:\.\d{1,6})?)\s*[%％])?")
SUBGROUP_HEADING = re.compile(r"^(?:实验组|对照组|观察组|干预组|基线|干预前|干预后|随访(?:期|结果)?|研究[一二三四\d]+)[：:]?$")


@dataclass(frozen=True)
class Claim:
    line: int
    section: str
    sentence: str
    value: Decimal
    precision: int | None
    calculation: str = ""


def measure(sentence):
    text = sentence.rstrip("。！？；;").strip()
    for pattern in (RATE, COUNT, GROUP_SIZE, PASS_COUNTS):
        m = pattern.fullmatch(text)
        if not m:
            continue
        group = m["group"] or "总体"
        if group == "全体受试者":
            group = "总体"
        if pattern is GROUP_SIZE:
            return (group, "样本量"), Decimal(m["count"]), 0, ""
        if pattern is COUNT:
            stage = m["stage"]
            return (group, stage + "人数" if stage != "样本量" else stage), Decimal(m["count"]), 0, ""
        if pattern is RATE:
            value = Decimal(m["rate"])
            if value <= 100:
                return (group, "通过率"), value, -value.as_tuple().exponent, ""
        else:
            passed, total = int(m["passed"]), int(m["total"])
            if 0 <= passed <= total and total:
                if m["reported"]:
                    value = Decimal(m["reported"])
                    if value <= 100:
                        return (group, "通过率"), value, -value.as_tuple().exponent, ""
                    return None
                return (group, "通过率"), Decimal(passed)*100/total, None, f"{passed} ÷ {total} × 100%"
    return None


def agrees(left, right):
    digits = [p for p in (left.precision, right.precision) if p is not None]
    if not digits:
        return left.value == right.value
    unit = Decimal(1).scaleb(-min(digits))
    return left.value.quantize(unit, rounding=ROUND_HALF_UP) == right.value.quantize(unit, rounding=ROUND_HALF_UP)


def cross_section_issues(rows, *, on_match=None):
    section = ""
    groups = defaultdict(lambda: defaultdict(list))
    for line, (text, style, level, *_) in enumerate(rows, 1):
        heading = TITLE.fullmatch(text.strip())
        if heading:
            section, text = heading[1], heading[2] or ""
        elif level or style.lower().startswith(("heading", "标题")) or OTHER_HEADING.match(text.strip()) or SUBGROUP_HEADING.fullmatch(text.strip()):
            section = ""
        if not section:
            continue
        for sentence in SENTENCE.findall(text):
            sentence = sentence.strip()
            result = measure(sentence)
            if result:
                key, value, precision, calculation = result
                groups[key][section].append(Claim(line, section, sentence, value, precision, calculation))

    issues = []
    for (group, metric), sections in groups.items():
        # Ambiguous repeats within a section may describe separate populations.
        anchors = [claims[0] for claims in sections.values() if len(claims) == 1]
        for index, current in enumerate(anchors):
            prior = next((other for other in anchors[:index] if not agrees(current, other)), None)
            if prior:
                basis = [f"【{prior.section} · 第 {prior.line} 段】{prior.sentence}"]
                for entry in (prior, current):
                    if entry.calculation:
                        basis.append(f"{entry.section}按人数换算：{entry.calculation} ≈ {entry.value:.2f}%")
                basis.append(f"与「{current.section}」报告的{group}{metric}不同，请核对统计范围及原始记录。")
                issues.append((current.line, "跨章节数据待核实", current.sentence, "\n".join(basis)))
            elif index and on_match is not None:
                first = anchors[0]
                on_match(current.line, current.sentence,
                         f"与「{first.section}」第 {first.line} 段的{group}{metric}一致。\n{first.sentence}")
    return issues
