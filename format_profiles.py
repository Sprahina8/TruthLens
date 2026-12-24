"""Versioned rules for the public templates offered in the submission form."""
import io
import re
from dataclasses import dataclass
from urllib.parse import quote
from xml.etree import ElementTree as ET
from zipfile import ZipFile


GENERAL = "general"
COLLEGE = "gdufe-2021"
JOURNAL = "yxnu-journal-2025"
PROFILES = {
    GENERAL: ("通用 · 全文一致性", "", "标题层级、同级标题显式版式、图表及引用编号"),
    COLLEGE: ("毕业论文 · 广东财经大学本科基础版",
              "https://rlzy.gdufe.edu.cn/2021/1231/c7271a153096/page.htm",
              "编号标题字号、各节页边距及中文摘要篇幅"),
    JOURNAL: ("期刊投稿 · 玉溪师范学院学报",
              "https://publishmedia.cbpt.cnki.net/portal/minio/webs/yxsg/media/web/2025/08/28/"
              + quote("《玉溪师范学院学报》论文写作与编排规范.pdf"),
              "中文摘要篇幅、摘要中的数字型文献标注、中文关键词数量"),
}
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
KEYWORDS = re.compile(r"^\s*(?:中文)?关\s*键\s*[词字]\s*[:：]\s*(.*)$")
ABSTRACT = re.compile(r"^\s*[【\[]?\s*(?:中文|内容)?摘\s*要\s*(?:[】\]]\s*[:：]?|[:：]|$)\s*(.*)$")
ABSTRACT_END = re.compile(r"^(?:Abstract\b|引\s*言|目\s*录|第.{1,6}章|参考文献|1[.、\s])", re.I)
SECTION_END = re.compile(r"^(?:方法|研究方法|材料与方法|结果|实验结果|研究结果|讨论|结论)(?:\s*[：:]|\s*$)")
MARGINS = (("top", "上"), ("bottom", "下"), ("left", "左"), ("right", "右"))
COLLEGE_SIZES = (16, 15, 14)
COLLEGE_MARGINS = (2.54, 2.54, 3, 2.2)


def describe_range(bounds):
    minimum, maximum = bounds
    if minimum is None:
        return f"不超过 {maximum}"
    if maximum is None:
        return f"至少 {minimum}"
    return f"{minimum} 至 {maximum}"


@dataclass(frozen=True)
class CustomStandard:
    name: str
    abstract: tuple = (None, None)
    keywords: tuple = (None, None)
    no_abstract_refs: bool = False
    heading_sizes: tuple = (None, None, None)
    margins: tuple = (None, None, None, None)
    manual: str = ""

    def __post_init__(self):
        name = " ".join(self.name.split())
        if not 1 <= len(name) <= 60:
            raise ValueError("请输入 1 至 60 个字符的标准名称。")
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "manual", self.manual.strip())
        for field in ("abstract", "keywords", "heading_sizes", "margins"):
            object.__setattr__(self, field, tuple(getattr(self, field)))
        for bounds, limit, label in ((self.abstract, 20_000, "摘要篇幅"), (self.keywords, 100, "关键词数量")):
            low, high = bounds
            if any(value is not None and (type(value) is not int or not 0 <= value <= limit) for value in bounds):
                raise ValueError(f"{label}请输入 0 至 {limit} 的整数。")
            if low is not None and high is not None and low > high:
                raise ValueError(f"{label}的最少值不能大于最多值。")
        if any(size is not None and (not 1 <= size <= 100 or size * 2 % 1) for size in self.heading_sizes):
            raise ValueError("标题字号请输入 1 至 100 磅，精确到半磅。")
        if any(margin is not None and not 0 <= margin <= 20 for margin in self.margins):
            raise ValueError("页边距请输入 0 至 20 厘米。")
        if len(self.manual) > 2_000:
            raise ValueError("人工核对要求请控制在 2,000 个字符内。")
        if not (self.rule_labels() or self.manual):
            raise ValueError("请至少填写一项检查规则或人工核对要求。")

    def rule_labels(self):
        labels = []
        if any(value is not None for value in self.abstract):
            labels.append(f"中文摘要篇幅 {describe_range(self.abstract)} 字")
        if any(value is not None for value in self.keywords):
            labels.append(f"中文关键词数量 {describe_range(self.keywords)} 个")
        if self.no_abstract_refs:
            labels.append("摘要避免使用数字型文献标注")
        labels.extend(f"{level} 级编号标题 {size:g} 磅" for level, size in enumerate(self.heading_sizes, 1)
                      if size is not None)
        labels.extend(f"{label}页边距 {cm:g} 厘米" for (_, label), cm in zip(MARGINS, self.margins) if cm is not None)
        return labels


def word_layout(raw, rows, add, *, heading_sizes=COLLEGE_SIZES, margins_cm=COLLEGE_MARGINS, custom=False):
    with ZipFile(io.BytesIO(raw)) as archive:
        def xml(path):
            info = archive.getinfo(path)
            if info.file_size > 8_000_000:
                raise ValueError("文档样式或正文过大，请分章节检测。")
            return ET.fromstring(archive.read(info))
        body = xml("word/document.xml").find(W+"body")
        styles = xml("word/styles.xml") if "word/styles.xml" in archive.namelist() else ET.Element("styles")
    indexed = {s.get(W+"styleId"): s for s in styles.findall(W+"style")}
    default_style = next((k for k,s in indexed.items() if s.get(W+"type") == "paragraph"
                          and s.get(W+"default") in ("1","true")), None)
    default_size = styles.find(f"{W}docDefaults/{W}rPrDefault/{W}rPr/{W}sz")

    def attribute(node, path):
        element = node.find(path)
        return element.get(W+"val") if element is not None else None

    def style_size(style):
        seen = set()
        while style in indexed and style not in seen:
            seen.add(style)
            size = attribute(indexed[style], f"{W}rPr/{W}sz")
            if size:
                return size
            style = attribute(indexed[style], W+"basedOn")
        return None

    measured = set()
    uncertain = set()
    line, section_start, section_no = 0, 1, 0
    from paper_upload import word_children, word_text
    for node in word_children(body):
        section = None
        if node.tag == W+"p":
            text = word_text(node).strip()
            if text:
                line += 1
                match = re.match(r"^(?:第[一二三四五六七八九十百\d]+章|([1-9]\d*(?:\.\d+){0,2})[、.\s]+)\s*\S", text)
                style = rows[line-1][1].lower()
                is_heading = rows[line-1][2] or style.startswith(("标题","heading")) or text.startswith("第")
                if match and is_heading and not style.startswith(("toc","目录")):
                    level = match[1].count(".")+1 if match[1] else 1
                    points = heading_sizes[level - 1]
                    if points is not None:
                        label = f"{level} 级编号标题字号" if custom else "编号标题字号"
                        paragraph_style = attribute(node, f"{W}pPr/{W}pStyle") or default_style
                        base_size = style_size(paragraph_style) or (default_size.get(W+"val") if default_size is not None else None)
                        sizes = set()
                        for run in node.iter(W+"r"):
                            if not any((t.text or "").strip() for t in run.findall(W+"t")):
                                continue
                            size = (attribute(run, f"{W}rPr/{W}sz") or
                                    style_size(attribute(run, f"{W}rPr/{W}rStyle")) or base_size)
                            if size and size.isdigit():
                                sizes.add(int(size))
                            else:
                                uncertain.add(label)
                        if sizes:
                            measured.add(label)
                        if sizes - {points * 2}:
                            actual = "、".join(f"{n/2:g}" for n in sorted(sizes))
                            source = "自定义标准要求" if custom else "本科基础版第二节规定"
                            add(line, text, f"{source} {level} 级标题为 {points:g} 磅，本段识别到 {actual} 磅。")
            section = node.find(f"{W}pPr/{W}sectPr")
        elif node.tag == W+"sectPr":
            section = node
        if section is not None:
            section_no += 1
            margins = section.find(W+"pgMar")
            incorrect = []
            for (attr, label), cm in zip(MARGINS, margins_cm):
                if cm is None:
                    continue
                check = f"{label}页边距" if custom else "页边距"
                value = margins.get(W+attr,"") if margins is not None else ""
                if not value.lstrip("-").isdigit():
                    uncertain.add(check)
                    continue
                measured.add(check)
                actual = int(value)*2.54/1440
                if abs(actual-cm) > .015:
                    incorrect.append(f"{label} {actual:.2f} cm（要求 {cm:g} cm）")
            if incorrect:
                anchor = min(section_start, len(rows))
                source = "自定义标准" if custom else "本科基础版第四节"
                add(anchor, rows[anchor-1][0], f"第 {section_no} 节页边距与{source}不同。" + "，".join(incorrect))
            section_start = line + 1
    return measured, uncertain


def check_template(profile, rows, raw, filetype, *, measured_items=None):
    issues, measured, uncertain = [], set(), set()
    if profile == GENERAL:
        return issues, []

    def add(line, quote_text, reason):
        issues.append((line, "模板格式待核实", quote_text, reason))

    custom = profile if isinstance(profile, CustomStandard) else None
    expected = set()
    abstract_bounds = custom.abstract if custom else ((None, 300) if profile == COLLEGE else (100, 300))
    keyword_bounds = custom.keywords if custom else ((3, 8) if profile == JOURNAL else (None, None))
    abstract_rules = any(value is not None for value in abstract_bounds)
    keyword_rules = any(value is not None for value in keyword_bounds)
    no_refs = custom.no_abstract_refs if custom else profile == JOURNAL
    if abstract_rules:
        expected.add("中文摘要篇幅")
    if keyword_rules:
        expected.add("中文关键词数量")
    if no_refs:
        expected.add("摘要文献标注")

    if profile == COLLEGE:
        expected.update(("编号标题字号", "页边距"))
        if filetype == "docx":
            measured, uncertain = word_layout(raw, rows, add)
    elif custom:
        word_checks = {f"{level} 级编号标题字号" for level, size in enumerate(custom.heading_sizes, 1)
                       if size is not None}
        word_checks.update(f"{label}页边距" for (_, label), cm in zip(MARGINS, custom.margins) if cm is not None)
        expected.update(word_checks)
        if word_checks and filetype == "docx":
            measured, uncertain = word_layout(raw, rows, add, heading_sizes=custom.heading_sizes,
                                             margins_cm=custom.margins, custom=True)

    def outside(value, bounds):
        low, high = bounds
        return (low is not None and value < low) or (high is not None and value > high)

    def review_abstract(index, parts):
        if index is None or not parts:
            return
        if abstract_rules:
            measured.add("中文摘要篇幅")
            if profile == COLLEGE:
                size = sum(len(re.findall(r"[\u3400-\u9fff]", part)) for _, part in parts)
                rule = "本科基础版第二节要求不超过 300 个汉字"
            else:
                size = sum(sum(c.isalnum() for c in part) for _, part in parts)
                rule = (f"自定义标准要求摘要 {describe_range(abstract_bounds)} 字" if custom
                        else "投稿规范第 4 项建议 100 至 300 字")
            if outside(size, abstract_bounds):
                add(index, rows[index-1][0], f"{rule}，本次计得 {size} 字。")
        if no_refs:
            measured.add("摘要文献标注")
            for location, part in parts:
                for ref in re.finditer(r"[\[［]\d+(?:\s*[,，、–-]\s*\d+)*[\]］]", part):
                    source = "自定义标准" if custom else "投稿规范第 4 项"
                    add(location, ref[0], f"{source}要求摘要避免出现参考文献号，请核对此标注。")

    abstract = None
    abstract_parts = []
    for line, row in enumerate(rows, 1):
        text = row[0]
        heading = ABSTRACT.fullmatch(text)
        if heading:
            if custom:
                review_abstract(abstract, abstract_parts)
            abstract = line
            abstract_parts = [(line, heading[1])] if heading[1] else []
            continue
        keywords = KEYWORDS.fullmatch(text)
        if keywords:
            if keyword_rules and (custom or keywords[1].strip()):
                terms = [s.strip() for s in re.split("[;；,，、]", keywords[1]) if s.strip()]
                measured.add("中文关键词数量")
                if outside(len(terms), keyword_bounds):
                    rule = (f"自定义标准要求 {describe_range(keyword_bounds)} 个中文关键词" if custom
                            else "投稿规范第 5 项建议 3 至 8 个中文关键词")
                    add(line, text, f"{rule}，按标点分隔识别到 {len(terms)} 个。")
            review_abstract(abstract, abstract_parts)
            abstract = None
        elif abstract is not None:
            if row[2] or ABSTRACT_END.match(text) or (custom and SECTION_END.match(text)):
                if custom:
                    review_abstract(abstract, abstract_parts)
                abstract = None
            else:
                abstract_parts.append((line, text))
    if custom:
        review_abstract(abstract, abstract_parts)
    if measured_items is not None:
        measured_items.update(measured)
    notes = [f"{k}：已核对可识别部分。" for k in sorted(measured)]
    notes.extend(f"{k}：未取得完整可读的版式或文本标记。" for k in sorted(expected-measured | uncertain))
    return issues, notes
