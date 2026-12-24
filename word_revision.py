"""In-memory WordprocessingML edits. Keep unrelated package parts intact."""
from collections import defaultdict
from datetime import datetime, timezone
from difflib import SequenceMatcher
from io import BytesIO
import re
from xml.dom import minidom
from xml.parsers.expat import ExpatError
from zipfile import ZipFile, ZIP_DEFLATED

from proofreading import extract_doc
from paper_upload import word_children, word_text, cell_groups

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
REL = "http://schemas.openxmlformats.org/package/2006/relationships"
OFFICE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
CT = "http://schemas.openxmlformats.org/package/2006/content-types"
MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml."
DOC = "word/document.xml"
COMMENTS = "word/comments.xml"
RELS = "word/_rels/document.xml.rels"
TYPES = "[Content_Types].xml"
INVALID = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def _xml(raw):
    try:
        doc = minidom.parseString(raw)
        if doc.doctype:
            raise ValueError("不支持含 DTD 的 Word 部件。")
        if doc.documentElement.namespaceURI == W:
            doc.documentElement.setAttribute("xmlns:w", W)
        return doc
    except ExpatError as exc:
        raise ValueError("无法读取 Word 的批注或文档结构。") from exc


def _parts(raw):
    if not raw:
        return {
            TYPES: (f'<Types xmlns="{CT}"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                    f'<Default Extension="xml" ContentType="application/xml"/><Override PartName="/{DOC}" ContentType="{MIME}document.main+xml"/></Types>').encode(),
            "_rels/.rels": (f'<Relationships xmlns="{REL}"><Relationship Id="rId1" Type="{OFFICE}/officeDocument" Target="{DOC}"/></Relationships>').encode(),
            DOC: f'<w:document xmlns:w="{W}"><w:body/></w:document>'.encode(),
        }
    with ZipFile(BytesIO(raw)) as archive:
        if sum(i.file_size for i in archive.infolist()) > 64_000_000 or len(archive.namelist()) > 5000:
            raise ValueError("解压后的 Word 文件过大，请在 Word 中修改。")
        if any(n.startswith("_xmlsignatures/") for n in archive.namelist()):
            raise ValueError("请先另存为未签名的 Word 副本。")
        return {n: archive.read(n) for n in archive.namelist()}


def _add(parent, name, **attrs):
    child = parent.ownerDocument.createElementNS(W, "w:"+name)
    for key, value in attrs.items():
        child.setAttributeNS(W, "w:"+key, str(value))
    return parent.appendChild(child)


def _set(node, text):
    while node.firstChild:
        node.removeChild(node.firstChild)
    node.setAttribute("xml:space", "preserve")
    node.appendChild(node.ownerDocument.createTextNode(INVALID.sub("", text)))


def _value(node):
    return "".join(n.data for n in node.childNodes if n.nodeType in (n.TEXT_NODE, n.CDATA_SECTION_NODE))


def _nodes(node, tag):
    return node.getElementsByTagNameNS(W, tag)


def _text(node):
    return word_text(node)


def _comments(parts):
    rels = _xml(parts.get(RELS, f'<Relationships xmlns="{REL}"/>'.encode()))
    root = rels.documentElement
    links = rels.getElementsByTagNameNS(REL, "Relationship")
    ids = {link.getAttribute("Id") for link in links}
    existing = next((x for x in links if x.getAttribute("Type")==OFFICE+"/comments"), None)
    if existing and existing.getAttribute("Target") not in ("comments.xml","/word/comments.xml"):
        raise ValueError("此文件使用特殊批注路径，请在 Word 中另存为普通 DOCX。")
    if not existing:
        n = 1
        while f"rId{n}" in ids:
            n += 1
        link = root.appendChild(rels.createElementNS(REL,"Relationship"))
        link.setAttribute("xmlns",REL)
        link.setAttribute("Id",f"rId{n}")
        link.setAttribute("Type",OFFICE+"/comments")
        link.setAttribute("Target","comments.xml")
        parts[RELS] = rels.toxml("utf-8")
    if TYPES not in parts:
        raise ValueError("原文件缺少 Word 类型声明。")
    types = _xml(parts[TYPES])
    if not any(x.getAttribute("PartName")=="/"+COMMENTS for x in types.getElementsByTagNameNS(CT,"Override")):
        entry = types.documentElement.appendChild(types.createElementNS(CT,"Override"))
        entry.setAttribute("xmlns",CT)
        entry.setAttribute("PartName","/"+COMMENTS)
        entry.setAttribute("ContentType",MIME+"comments+xml")
        parts[TYPES] = types.toxml("utf-8")
    return _xml(parts.get(COMMENTS, f'<w:comments xmlns:w="{W}"/>'.encode()))


def _segments(p, cuts):
    """Split plain runs at offsets once. Complex spans retain their enclosing element."""
    out, pos = [], 0
    for node in list(p.childNodes):
        if node.nodeType != node.ELEMENT_NODE:
            continue
        text = _text(node)
        if not text:
            continue
        end = pos + len(text)
        boundaries = sorted(x for x in cuts if pos < x < end)
        simple = node.namespaceURI==W and node.localName=="r" and len(_nodes(node,"t"))==1 and all(
            c.namespaceURI==W and c.localName in ("rPr","t") for c in node.childNodes if c.nodeType==c.ELEMENT_NODE)
        if boundaries and simple:
            start = pos
            for stop in boundaries+[end]:
                clone = node.cloneNode(True)
                _set(_nodes(clone,"t")[0], text[start-pos:stop-pos])
                p.insertBefore(clone,node)
                out.append((start,stop,clone))
                start = stop
            p.removeChild(node)
        else:
            out.append((pos,end,node))
        pos = end
    return out


def _annotate(parts, doc, paragraphs, rows, entries):
    comments = _comments(parts)
    ids = [n.getAttributeNS(W,"id") for tree,tag in ((comments,"comment"),(doc,"commentReference"),
           (doc,"commentRangeStart"),(doc,"commentRangeEnd")) for n in _nodes(tree,tag)]
    base = max([int(x) for x in ids if x.isdecimal()]+[-1])+1
    offsets, pos = {}, 0
    for line,row in enumerate(rows,1):
        offsets[line] = pos
        pos += len(row[0])+1
    paper = "\n".join(row[0] for row in rows)
    cuts, spans = defaultdict(set), []
    tables = list(word_children(_nodes(doc,"body")[0],"tbl"))
    table_paragraphs, cell_lines = {}, {}
    for i,(item,body) in enumerate(entries,base):
        line = item.line
        if item.cell:
            t,r,c,ordinal = item.cell
            if not 1<=t<=len(tables) or ordinal<0:
                raise ValueError("表格批注需要对应的 Word 原件。")
            if t not in table_paragraphs:
                table=tables[t-1]
                indices={p:j for j,p in enumerate(_nodes(table,"p"))}
                table_paragraphs[t] = {(row,col,indices[p]):(group,j)
                                       for row,col,group in cell_groups(table)
                                       for j,p in enumerate(group)}
            if item.cell not in cell_lines:
                group,start=table_paragraphs[t].get((r,c,ordinal),([],0))
                # Older scans stored one paragraph per part. Verify exactly
                # the stored span, never infer a continuation in the next cell.
                group=group[start:start+item.cell_text.count("\n")+1]
                if not group or "\n".join(_text(p).strip() for p in group)!=item.cell_text:
                    raise ValueError("单元格已变化，请重新上传 Word 原件后复检。")
                cell_lines[item.cell] = len(paragraphs)+1
                cursor=0
                for p in group:
                    paragraphs.append(p)
                    offsets[len(paragraphs)] = cursor
                    cursor+=len(_text(p).strip())+1
            line = cell_lines[item.cell]+item.cell_text.count("\n",0,item.offset)
        target = item.cell_text if item.cell else paper
        if not item.quote or not target.startswith(item.quote,item.offset):
            raise ValueError("批注与原文不一致，请刷新报告。")
        last = line+item.quote.count("\n")
        def index(n, offset):
            raw = _text(paragraphs[n-1])
            return offset-offsets[n]+len(raw)-len(raw.lstrip())
        a, b = index(line,item.offset), index(last,item.offset+len(item.quote))
        cuts[line].add(a)
        cuts[last].add(b)
        spans.append((line,a,last,b,i))
        note = _add(comments.documentElement,"comment",id=i,author="TruthLens",initials="TL",
                    date=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
        para = _add(note,"p")
        _add(_add(para,"r"),"annotationRef")
        for j,text in enumerate(body.splitlines()):
            if j:
                _add(_add(para,"r"),"br")
            _set(_add(_add(para,"r"),"t"),text)
    segments = {line:_segments(paragraphs[line-1],points) for line,points in cuts.items()}
    for line,a,last,b,i in spans:
        first = next((n for _,end,n in segments[line] if end>a),None)
        final = next((n for start,_,n in reversed(segments[last]) if start<b),None)
        if first is None or final is None:
            raise ValueError("无法定位跨段批注，请核对原文。")
        p,q = paragraphs[line-1],paragraphs[last-1]
        marker = _add(p,"commentRangeStart",id=i)
        p.insertBefore(marker,first)
        after = final.nextSibling
        end = _add(q,"commentRangeEnd",id=i)
        run = _add(q,"r")
        _add(_add(run,"rPr"),"rStyle",val="CommentReference")
        _add(run,"commentReference",id=i)
        q.insertBefore(end,after)
        q.insertBefore(run,after)
    parts[COMMENTS] = comments.toxml("utf-8")


def _replace(p, new):
    nodes = _nodes(p,"t")
    if any(_nodes(p,tag) for tag in ("fldChar","instrText","del","ins","fldSimple","drawing","object","pict","sdt")) or any(
            t.parentNode.localName!="r" or t.parentNode.parentNode!=p for t in nodes):
        raise ValueError("修改段落含图片、域、修订或嵌套内容，请在 Word 中修改后上传。")
    raw = _text(p)
    new = raw[:len(raw)-len(raw.lstrip())]+new+raw[len(raw.rstrip()):]
    # Each replacement inherits the first affected run's style. Keep unchanged text in its own run.
    chunks = [_value(t) for t in nodes]
    out = [""]*len(nodes)
    k = offset = 0
    for op,a,b,c,d in SequenceMatcher(None,raw,new,autojunk=len(raw)>1200).get_opcodes():
        while k<len(nodes)-1 and offset+len(chunks[k])<=a:
            offset += len(chunks[k])
            k += 1
        if op!="equal":
            out[k] += new[c:d]
        else:
            while a<b:
                stop = min(b,offset+len(chunks[k]))
                out[k] += raw[a:stop]
                a = stop
                if a<b:
                    offset = stop
                    k += 1
    for t,value in zip(nodes,out):
        _set(t,value)


def word_copy(raw, rows, *, edits=None, entries=()):
    if entries and edits:
        raise ValueError("新稿需要复检后才能重新定位批注。")
    parts = _parts(raw)
    doc = _xml(parts[DOC])
    body = _nodes(doc,"body")[0]
    if not raw:
        for row in rows:
            _set(_add(_add(_add(body,"p"),"r"),"t"),row[0])
    paragraphs = [n for n in word_children(body,"p") if _text(n).strip()]
    if [_text(p).strip() for p in paragraphs] != [r[0] for r in rows]:
        raise ValueError("Word 正文与该稿不一致，无法安全定位，请重新上传原件后复检。")
    if entries:
        _annotate(parts,doc,paragraphs,rows,entries)
    edits = edits or {}
    for line,text in edits.items():
        _replace(paragraphs[line-1],text)
    parts[DOC] = doc.toxml("utf-8")
    buffer = BytesIO()
    with ZipFile(buffer,"w",ZIP_DEFLATED) as archive:
        for name,blob in parts.items():
            archive.writestr(name,blob)
    result = buffer.getvalue()
    if [r[0] for r in extract_doc(result)[0]] != [edits.get(i,row[0]) for i,row in enumerate(rows,1)]:
        raise ValueError("导出后正文校验失败，请在 Word 中修改。")
    return result
