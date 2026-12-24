import re
from decimal import Decimal, ROUND_HALF_UP

from numeric_check import check_pass_rates
from paper_upload import read_upload, document_root, table_parts, scan_layout, word_children, word_text
from section_consistency import cross_section_issues
from plagiarism_skill import ENTRY, bibliography_bounds

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
FIG = re.compile(r"(图|表)\s*(\d+(?:[-.]\d+)*)")
GROUP = re.compile(r"(实验组|对照组|观察组|干预组)\s*(?:共|有|为|纳入|包含)?\s*(\d+)\s*人")
RATIO = re.compile(r"(?<![\d.])(\d{1,12})\s*[/／÷]\s*(\d{1,12})\s*[=＝]\s*(\d{1,3}(?:\.\d{1,6})?)\s*[%％]")
COUNT_RATE = re.compile(r"(\d{1,12})\s*人中[，,\s]*(?:有|共有)?\s*(\d{1,12})\s*人通过[，,\s]*(?:通过率|占比)(?:为|是)?\s*(\d{1,3}(?:\.\d{1,6})?)\s*[%％]")
SURVEY = re.compile(r"(?:本次(?:调查)?(?:共)?|共)?发[出放]\s*(\d{1,9})\s*份问卷[，,]\s*(?:共)?(?:收回|回收)\s*(\d{1,9})\s*份[，,]\s*回收率(?:为|是)?\s*(\d{1,3}(?:\.\d{1,6})?)\s*[%％]")


def extract_doc(data, *, preview=None):
    rows, tables = [], []
    root = document_root(data)
    def content(node):
        return word_text(node).strip()
    body = root.find(W+"body")
    if body is None:
        raise ValueError("Word 文件缺少可读取的正文。")
    for node in word_children(body):
        if node.tag == W+"p":
            text = content(node)
            if not text:
                continue
            style = node.find(f"{W}pPr/{W}pStyle")
            level = node.find(f"{W}pPr/{W}outlineLvl")
            tag = style.get(W+"val","") if style is not None else ""
            sizes = {s.get(W+"val") for s in node.findall(f"{W}r/{W}rPr/{W}sz")}
            spacing = node.find(f"{W}pPr/{W}spacing")
            line = spacing.get(W+"line") if spacing is not None else None
            outline = int(level.get(W+"val"))+1 if level is not None and level.get(W+"val","").isdigit() else None
            rows.append((text,tag,outline,tuple(sorted(filter(None,sizes))),line))
            if preview is not None:
                preview.append((len(rows), text))
        elif node.tag == W+"tbl":
            table = [[content(c) for c in word_children(tr,"tc")] for tr in word_children(node,"tr")]
            tables.append(table)
            if preview is not None:
                preview.extend((None, "　".join(cells)) for cells in table if any(cells))
        elif preview is not None:
            preview.extend((None, text) for paragraph in node.iter(W+"p") if (text := content(paragraph)))
    if tables and len(scan_layout(rows,table_parts(body))[0])>200_000:
        raise ValueError("正文与表格合计超过 20 万字符，请分章节检查。")
    return rows,tables


def read_manuscript(upload, text, *, preview=None, notes=None):
    if upload and text.strip():
        raise ValueError("请选择上传或粘贴其中一种方式。")
    if upload and upload.name.lower().endswith(".docx") and upload.size > 8_000_000:
        raise ValueError("文件请控制在 8 MB 内。")
    raw = upload.getvalue() if upload else text.encode()
    kind = upload.name.lower().split(".")[-1] if upload else "粘贴文本"
    if kind == "docx":
        rows, tables = extract_doc(raw, preview=preview)
    else:
        body = read_upload(upload,notes=notes) if upload else text
        rows = [(line.strip(), "", None, (), None) for line in body.splitlines() if line.strip()]
        tables = []
    cells = any(cell for grid in tables for tr in grid for cell in tr)
    if not (rows or preview or cells) or sum(len(row[0]) for row in rows) > 200_000:
        raise ValueError("请输入非空、总长不超过 20 万字符的正文。")
    return rows, tables, raw, kind


def audit(rows,tables, *, format_findings=None, coverage=None):
    """Return findings, optionally recording one matching example per checked category.

    A category with findings has coverage None, even when other examples match.
    A missing category means there was nothing the rule could compare.
    """
    findings, refs, captions, formats, group_counts = [], [], {}, {}, {}

    def record(category, line, quote, detail):
        if coverage is not None:
            coverage.setdefault(category, (line, quote, detail))

    def flag(category):
        if coverage is not None:
            coverage[category] = None

    last_level = 0
    for num,grid in enumerate(tables,1):
        if not grid:
            continue
        cols = [i for i,h in enumerate(grid[0]) if h in ("人数","例数","人数（人）","人数(人)")]
        for r,cells in enumerate(grid[1:],2):
            for c in cols:
                if c < len(cells) and cells[c].isdigit():
                    for label in cells:
                        if label in ("实验组","对照组","观察组","干预组"):
                            group_counts.setdefault(label,[]).append((int(cells[c]),f"第 {num} 个表格第 {r} 行"))
    for i,(text,style,level,sizes,line) in enumerate(rows,1):
        def add(category, kind, excerpt, reason):
            flag(category)
            findings.append((i,kind,excerpt,reason))
        def layout(category, excerpt, reason):
            add(category, "待核实", excerpt, reason)
            if format_findings is not None:
                format_findings.add(findings[-1])
        heading = re.match(r"^(\d+(?:\.\d+){0,4})[、.\s]+\S",text)
        named = re.fullmatch(r"(?:Heading|标题)\s*([1-9])",style,re.I)
        if level is None:
            if named:
                level=int(named[1])
            elif heading:
                level=heading[1].count(".")+1
            elif re.match(r"^第[一二三四五六七八九十\d]+章",text):
                level=1
        if level and level<=9:
            if last_level:
                if level>last_level+1:
                    layout("标题层级", text, f"从 {last_level} 级直接进入 {level} 级，请核对标题层级。")
                else:
                    record("标题层级", i, text, "识别到的标题层级未发现跳级。")
            last_level=level
            for field,value in [("显式字号",sizes),("显式行距",line)]:
                if value:
                    prior=formats.setdefault((level,field),(i,value))
                    if prior[0] != i:
                        if value!=prior[1]:
                            layout("Word 标题版式", text, f"本标题的{field}与第 {prior[0]} 段同级标题不同，请核对。")
                        else:
                            record("Word 标题版式", i, text, f"本标题的{field}与第 {prior[0]} 段同级标题一致。")
        caption=FIG.match(text)
        if caption and re.match(r"^(?:$|[：:\s])",text[caption.end():]):
            key=caption.groups()
            if key in captions:
                layout("图表编号", text, f"第 {captions[key]} 段已使用相同编号。")
            if key[1].isdigit() and int(key[1])>1 and (key[0],str(int(key[1])-1)) not in captions:
                layout("图表编号", text, "未在前文识别到相邻的上一编号，请核对图表题注。")
            else:
                record("图表编号", i, text, "已核对识别到的图表题注编号。")
            captions[key]=i
        else:
            refs.extend((i,m.groups(),m[0]) for m in FIG.finditer(text))
        for check in check_pass_rates(text):
            detail = (check.formula + " " + check.explanation).strip()
            if check.status!="match":
                add("比例与通过率", "确定错误", check.quote, detail)
            else:
                record("比例与通过率", i, check.quote, detail)
        for sentence in re.split(r"[。！？；;]", text):
            survey = SURVEY.fullmatch(sentence.strip())
            if survey:
                total, returned, reported = map(Decimal, survey.groups())
                if total and returned <= total:
                    exact = (returned*100/total).quantize(Decimal(1).scaleb(reported.as_tuple().exponent), rounding=ROUND_HALF_UP)
                    if exact != reported:
                        add("比例与通过率", "确定错误", survey[0], f"{returned} ÷ {total} × 100% = {exact}%（按原文精度取整）。请核对问卷回收率。")
                    else:
                        record("比例与通过率", i, survey[0], f"{returned} ÷ {total} × 100% 按原文精度取整后与 {reported}% 一致。")
                else:
                    add("比例与通过率", "待核实", survey[0], "请核对发放和收回的问卷数量及统计口径。")
        for pattern in (RATIO,COUNT_RATE):
            for match in pattern.finditer(text):
                a,b,value=map(Decimal,match.groups())
                if pattern is COUNT_RATE:
                    a,b=b,a
                if not b:
                    add("比例与通过率", "确定错误", match[0], "分母为零，无法计算百分比。")
                else:
                    expected=(100*a/b).quantize(Decimal(1).scaleb(value.as_tuple().exponent),rounding=ROUND_HALF_UP)
                    if expected!=value:
                        add("比例与通过率", "确定错误", match[0], f"{a} ÷ {b} × 100% = {expected}%（按原文精度取整）。请核对操作数和百分比。")
                    else:
                        record("比例与通过率", i, match[0], f"{a} ÷ {b} × 100% 按原文精度取整后与 {value}% 一致。")
        for match in GROUP.finditer(text):
            options=group_counts.get(match[1],[])
            if len(options)!=1 or re.search(r"随访|基线|干预前|干预后|招募|脱落|剔除|20\d\d年",text):
                continue
            for n,loc in options:
                if n!=int(match[2]):
                    add("数据一致性", "待核实", match[0], f"{loc} 的{match[1]}人数为 {n}，请核对样本范围或原始记录。")
                else:
                    record("数据一致性", i, match[0], f"与{loc}的{match[1]}人数一致。")
    for i,key,quote in refs:
        if key not in captions:
            flag("图表编号")
            findings.append((i,"待核实",quote,"未在正文段落找到对应题注，请核对编号或图片内标题。"))
            if format_findings is not None:
                format_findings.add(findings[-1])
        else:
            record("图表编号", i, quote, f"引用的编号与第 {captions[key]} 段的题注对应。")
    manuscript = "\n".join(row[0] for row in rows)
    heading,start,end = bibliography_bounds(manuscript)
    if heading < len(manuscript):
        entries = {m[1] or m[2] for m in ENTRY.finditer(manuscript,start,end)}
        if entries:
            offset = 0
            for i,row in enumerate(rows,1):
                if offset >= heading:
                    break
                prefix = row[0][:heading-offset]
                offset += len(row[0])+1
                for m in re.finditer(r"[\[［〔【](\d+)[\]］〕】]",prefix):
                    if m[1] not in entries:
                        flag("引用编号")
                        findings.append((i,"待核实",m[0],"参考文献表中未找到对应的编号条目。"))
                        if format_findings is not None:
                            format_findings.add(findings[-1])
                    else:
                        record("引用编号", i, m[0], "可在参考文献表中找到该编号。")
    section_findings = cross_section_issues(rows, on_match=lambda *example: record("数据一致性", *example))
    if section_findings:
        flag("数据一致性")
    findings.extend(section_findings)
    return sorted(findings,key=lambda item:item[0])
