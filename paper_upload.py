import io
from zipfile import ZipFile
from xml.etree import ElementTree as ET

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
# Distinguish cell boundaries from ordinary paragraph and page breaks.
CELL_BREAK = "\n\u2063\n"
SCAN_TYPES = ["pdf", "png", "jpg", "jpeg"]
PAPER_TYPES = ["docx", "txt", "md", *SCAN_TYPES]


def document_root(data):
    with ZipFile(io.BytesIO(data)) as archive:
        info = archive.getinfo("word/document.xml")
        if info.file_size > 8_000_000:
            raise ValueError("Word 正文过大，请分章节比对。")
        return ET.fromstring(archive.read(info))


def _tag(node):
    if hasattr(node,"tag"):
        return node.tag
    return W+node.localName if node.namespaceURI==W[1:-1] else ""


def _children(parent):
    if hasattr(parent,"tag"):
        return iter(parent)
    return (n for n in parent.childNodes if n.nodeType==n.ELEMENT_NODE)


def _control(node):
    for child in _children(node):
        if _tag(child)==W+"sdtPr":
            for prop in _children(child):
                if _tag(prop)==W+"showingPlcHdr":
                    value = prop.get(W+"val") if hasattr(prop,"tag") else prop.getAttributeNS(W[1:-1],"val")
                    if value not in ("0","false","off"):
                        return None
        elif _tag(child)==W+"sdtContent":
            return child
    return None


def word_children(parent, tag=None):
    """Transparent content controls for both the ET reader and DOM exporter."""
    for child in _children(parent):
        if _tag(child)==W+"sdt":
            content=_control(child)
            if content is not None:
                yield from word_children(content,tag)
        elif tag is None or _tag(child)==W+tag:
            yield child


def word_text(node):
    if _tag(node)==W+"t":
        if hasattr(node,"tag"):
            return node.text or ""
        return "".join(n.data for n in node.childNodes if n.nodeType in (n.TEXT_NODE,n.CDATA_SECTION_NODE))
    if _tag(node)==W+"sdt":
        node=_control(node)
        if node is None:
            return ""
    return "".join(word_text(child) for child in word_children(node))


def cell_groups(table):
    """Yield each physical cell's paragraphs, keeping nested tables isolated."""
    for r,tr in enumerate(word_children(table,"tr"),1):
        for c,tc in enumerate(word_children(tr,"tc"),1):
            group=[]
            for child in word_children(tc):
                if _tag(child)==W+"p" and word_text(child).strip():
                    group.append(child)
                elif _tag(child)==W+"tbl":
                    if group:
                        yield r,c,group
                        group=[]
                    for _,_,nested in cell_groups(child):
                        yield r,c,nested
            if group:
                yield r,c,group


def table_parts(body):
    """Keep table text in document order without changing proofreading line numbers.

    Store the number of preceding body paragraphs, Word table/row/cell ordinal,
    first paragraph ordinal within the table, and newline-joined cell text.
    Keeping the tuple unchanged also preserves old per-paragraph snapshots.
    """
    tables = []
    preceding = number = 0
    for node in word_children(body):
        if node.tag==W+"p":
            preceding += bool(word_text(node).strip())
        elif node.tag==W+"tbl":
            number += 1
            ordinals = {p:i for i,p in enumerate(node.iter(W+"p"))}
            for r,c,group in cell_groups(node):
                text="\n".join(word_text(p).strip() for p in group)
                tables.append((preceding,number,r,c,ordinals[group[0]],text))
    return tables


def scan_layout(rows, parts):
    """Return canonical text and a map from scan offsets to body or cell positions."""
    pieces,addresses = [],[]
    pos = cursor = 0
    def add(text,line,cell):
        nonlocal pos
        if addresses:
            separator = CELL_BREAK if cell or addresses[-1][2] else "\n"
            pieces.append(separator)
            pos += len(separator)
        addresses.append((pos,line,cell))
        pieces.append(text)
        pos += len(text)
    for i in range(len(rows)+1):
        if i:
            add(rows[i-1][0],i,None)
        while cursor<len(parts) and parts[cursor][0]==i:
            part = parts[cursor]
            add(part[-1],len(rows)+cursor+1,tuple(part[1:5]))
            cursor += 1
    if cursor!=len(parts):
        raise ValueError("表格与正文位置不一致，请重新上传原 Word 文件。")
    return "".join(pieces), addresses


def cell_label(cell):
    t,r,c,_ = cell
    return f"表 {t} · 第 {r} 行第 {c} 列"


def word_scan(data, *, cells=None, expected_rows=None):
    body = document_root(data).find(W+"body")
    if body is None:
        raise ValueError("Word 文件缺少可读取的正文。")
    rows = [(text,) for p in word_children(body,"p") if (text:=word_text(p).strip())]
    if expected_rows is not None and rows != [(row[0],) for row in expected_rows]:
        raise ValueError("历史稿的正文位置已变化，请重新上传原 Word 文件后检测。")
    parts = table_parts(body)
    text,addresses = scan_layout(rows,parts)
    if cells is not None:
        cells.extend((start,start+len(parts[line-len(rows)-1][-1]),cell_label(cell))
                     for start,line,cell in addresses if cell)
    return text,parts


def read_upload(file, *, cells=None, notes=None):
    data = file.getvalue()
    suffix = file.name.lower().rsplit(".", 1)[-1]
    if suffix in SCAN_TYPES:
        from pdf_reader import read_scan
        return read_scan(data, pdf=suffix == "pdf", cells=cells, notes=notes)
    if len(data) > 8_000_000:
        raise ValueError("每个文件请控制在 8 MB 以内。")
    if file.name.lower().endswith(".docx"):
        return word_scan(data,cells=cells)[0]
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("gb18030")
