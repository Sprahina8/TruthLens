"""Offline importer for dated public issues. See docs/chinese-fulltext.md for input names."""
import argparse
from collections import Counter, defaultdict
import gzip
import hashlib
import html
import json
from pathlib import Path
import re
import unicodedata

from build_chinese_fulltext import compact, DEST
from chinese_sources import GSP_KEYS, JOURNALS, LAW, LICENSE, PMC_JOURNALS, WISVORA, article_url, issue_url

JOURNAL_HEADERS = {name for _, name in JOURNALS.values()}


def read_pdf(path):
    import pypdfium2 as pdf
    doc = pdf.PdfDocument(str(path))
    try:
        if not 2 <= len(doc) <= 400:
            raise ValueError("page count")
        pages = []
        for i in range(len(doc)):
            page = doc[i]
            try:
                text = page.get_textpage().get_text_bounded()
                pages.append(unicodedata.normalize("NFKC", text).strip())
            finally:
                page.close()
        return pages
    finally:
        doc.close()


def strip_metadata(text):
    """Remove identifiable front matter and footnotes without truncating a chapter."""
    kept = []
    continuation = 0
    for line in text.splitlines():
        note = re.match(r"^[*#†\d. \uf020]*(?:(?:第[一二三四五六七八九十\d]+|主要|通讯|通信)?作者(?:简介|信息|介绍)|通讯作者|通信作者|"
                    r"基金项目|项目基金|课题项目|资助项目|收稿日期|作者信息|作者介绍|"
                    r"研究方向|联系电话|联系方式|通讯地址)\s*[:(]", line)
        if re.match(r"^\d+[.、][一-鿿]{2,6}\((?:19|20)\d\d[-—]", line) and "研究方向" in line:
            continue
        if note:
            continuation = 4
        if continuation:
            if not note and re.match(r"^(?:\d+(?:[.、 ]|[一-鿿])|引言|绪论|前言|[一二三四五六七八九十]、|"
                        r"[a-zA-Z]{3,} |关键词|摘\s*要)", line):
                continuation = 0
            else:
                continuation = 0 if line.endswith(("。", ".", "!”")) else continuation - 1
                continue
        if re.search(r"(?<!\d)1[3-9]\d{9}(?!\d)|(?:联系|手机|电话|邮箱|邮编|电邮)[:：]", line):
            continue
        kept.append(line)
    text = "\n".join(kept)
    # Several journals place an English title/translation between keywords and body.
    block = re.search(r"(?im)^关\s*键\s*词\s*:.*\n", text[:2000])
    if block:
        tail = text[block.end():]
        english = re.search(r"(?im)^abstract\s*:", tail[:1300])
        keywords = re.search(r"(?im)^key\s*words?\s*:", tail[:6200])
        if english and keywords and english.start() < keywords.start():
            intro = re.search(r"(?m)^.*[一-鿿]", tail[keywords.end():keywords.end()+900])
            if intro and not re.search("[一-鿿]", tail[:keywords.end()]):
                text = text[:block.end()] + tail[keywords.end()+intro.start():]
    return text


def trim_bibliography(text):
    # Some two-column PDFs attach the references heading to the last sentence.
    # A mention in prose alone is not sufficient to truncate the paper.
    start = re.search(r"\s参\s*考\s*文\s*献\s*[:：]?\s*(?=\[\s*1\s*\])", text)
    if start:
        return text[:start.start()].rstrip()
    for marker in re.finditer(r"(?m)^\[1\]\s*", text):
        tail = text[marker.end():]
        if (marker.start() > len(text)*.45 and re.search(r"\[2\].{1,350}\[3\]", tail[:900], re.S)
                and len(re.findall(r"\[(?:J|M|D|C|EB/OL)\]", tail[:650])) >= 2):
            return text[:marker.start()].rstrip()
    return text


def clean(pages, title, law=False):
    if any(not page.strip() for page in pages):
        raise ValueError("empty page")
    heading = compact(title)
    if heading[:12] not in compact(pages[0][:1600]):
        raise ValueError("title mismatch")
    lines = []
    for page in pages:
        if law:
            # Only remove a trailing block when numbered notes contain citation evidence.
            for marker in re.finditer(r"(?m)^\[\d{1,3}\][ \t]+\S",page):
                if marker.start() > len(page)*.22 and re.search(
                    r"参见|出版[社年]|[Pp]ress,|[Vv]ol\.|[Pp]p?\. ?\d|[12]\d{3} 年|https?://",
                    page[marker.start():]):
                    page=page[:marker.start()]
                    break
        for line in page.splitlines():
            line = line.replace("\x02", "").strip()
            if not line or re.fullmatch(r"[-·• ]*\d+[-·• ]*", line):
                continue
            if line in JOURNAL_HEADERS or line.startswith("GSP "):
                continue
            if re.search(r"shiharr\.com|cn\.sgsci\.org|@|\.{6}|^第\s*\d+\s*卷\s*第|"
                         r"^Volume \d+, Issue|^20\d\d\s*年\s*\d+\s*月|^\w+, 20\d\d$|"
                         r"第[一二三四五六七八九十\d ]+期\s*第\s*\d+\s*卷$|^.{1,30}et[. ]al\.:", line):
                continue
            if compact(line).strip("0123456789").endswith(heading):
                continue
            lines.append(line)
    text = "\n".join(lines)
    start = re.search(r"摘\s*要\s*[:：]?", text[:1800])
    if not start:
        raise ValueError("missing abstract")
    text = strip_metadata(text[start.start():])
    end = re.search(r"(?im)^(?:[\[【]?\s*参\s*考\s*文\s*献[\]】]?\s*[:：]?|references|Copyright ©|Abstracts and Tables of Contents)", text)
    if end:
        text = text[:end.start()]
    if not law:
        text = trim_bibliography(text)
    # Drop the duplicate English abstract but keep the Chinese introduction.
    if not law:
        abstract = re.search(r"(?im)^abstract?\s*:", text[:2500])
        if abstract:
            before = text[:abstract.start()]
            english = re.search(r"(?m)^[A-Z][A-Za-z \-,:’'&]{8,}", before)
            after = text[abstract.end():]
            intro = re.search(r"(?m)^(?:[01][.、 ]*\s*[一-鿿]|引\s*言|绪\s*论)", after[:2600])
            if english and intro and not re.search("[一-鿿]",after[:intro.start()]):
                text = before[:english.start()] + after[intro.start():]
    if len(re.findall(r"[一-鿿]", text))<1200 or len(text)>200000 or text.count("�")>10:
        raise ValueError("short or damaged")
    return text.strip()


def entry(j, volume, number, title, authors, pages, doi=""):
    if not authors or not re.search("[一-鿿]", title):
        raise ValueError("metadata")
    body = clean(pages, title, j=="law")
    return dict(journal=j, volume=volume, number=number, title=title, authors=authors,
                url=article_url(j,volume,number), doi=doi, license=LICENSE, body=body,
                sha256=hashlib.sha256(body.encode()).hexdigest())


def verified_name(name, header):
    """Some OJS records export given name first. Require the PDF to support the order."""
    parts = name.split()
    if (len(parts)==2 and all(re.fullmatch("[一-鿿]{1,3}", part) for part in parts)
            and compact(name) not in header and parts[1]+parts[0] in header):
        return parts[1]+parts[0]
    return name


def journal_item(path):
    j, vol, num = path.stem.split("-")
    url = article_url(j,vol,num)
    pages = read_pdf(path)
    doi = ""
    if j in GSP_KEYS:
        notice = re.sub(r"\s+", "", pages[-1]).lower()
        if ("creativecommons.org/licenses/by/4.0" not in notice or "ccby4.0" not in notice
                or "by-nc" in notice):
            raise ValueError("license")
        # The license can precede the last page's body, including continued sentences.
        pages[-1] = re.sub(r"(?is)Copyright\s*©.{0,420}?creativecommons\.org/licenses/by/4\.0/?",
                           "", pages[-1])
        match = re.search(r"(?i)\bdoi\s*:\s*(10\.\d{4,9}/[-a-z0-9._]+)", pages[0][:1600])
        if match and match[1].rstrip(".").endswith("." + num):
            doi = match[1].rstrip(".")
        toc = (path.parent/f"{j}-issue{vol}.html").read_text("utf8")
        block = next(b for b in toc.split('class="obj_article_summary"') if f'href="{url}"' in b)
        def field(pattern):
            match = re.search(pattern,block,re.S)
            if not match:
                raise ValueError("metadata")
            return html.unescape(re.sub("<[^>]+>","",match[1]).strip())
        title = field('href="'+re.escape(url)+'">(.+?)</a>')
        authors = re.sub(r"\s*\(Author\)", "", field('class="authors">(.+?)</div>'))
    else:
        doc = path.with_suffix(".html").read_text("utf8")
        meta = defaultdict(list)
        for key,val in re.findall(r'<meta name="DC\.([^"]+)"[^>]*content="([^"]+)"',doc):
            meta[key].append(html.unescape(val).strip())
        if not any(v.rstrip("/")==LICENSE.rstrip("/") for v in meta["Rights"]) or "by-nc/" in doc:
            raise ValueError("license")
        if url not in meta["Identifier.URI"] or JOURNALS[j][1] not in meta["Source"]:
            raise ValueError("metadata")
        title = meta["Title"][0]
        authors = "、".join(meta["Creator.PersonalName"])
        doi = next(iter(meta["Identifier.DOI"]),"")
        if j in ("eesp","eaha"):
            if (f'href="{issue_url(j,vol)}"' not in doc or not authors
                    or compact(meta["Creator.PersonalName"][0]) not in compact(pages[0][:1200])
                    or not re.fullmatch(r"10\.63221/"+j+r"\.[\w.-]+",doi,re.I)):
                raise ValueError("metadata")
            pages = ["\n".join(line for line in p.splitlines() if not re.search(
                      r"(?i)^Page \d+ .+|.+ Page \d+$|evidencein\.com|^10\.63221/(?:eesp|eaha)\.",line.strip()))
                     for p in pages]
        if j in WISVORA:
            header = compact(pages[0][:1200])
            names = [verified_name(name,header) for name in meta["Creator.PersonalName"]]
            authors = "、".join(names)
            printed = re.search(r"(?i)10\.70693/[-.a-z0-9]+",pages[0][:850])
            if (f'href="{issue_url(j,vol)}"' not in doc
                    or not re.fullmatch(r"10\.70693/[-.\w]+", doi)
                    or not names or not compact(names[0]) or compact(names[0]) not in header
                    or (printed and printed[0].rstrip(".").casefold()!=doi.casefold())):
                raise ValueError("metadata")
            # Keep the first body line of the next page even when a bio has no period.
            pages = [strip_metadata("\n".join(line.strip() for line in page.splitlines()
                     if line.strip() and not re.search(r"Journal of (?:Humanities and Social Sciences|Modern Educational Studies in China|Science and Technology|Medical Science Research)|ISSN 3079-|^第\s*\d+\s*卷 .{1,32}第\s*\d+\s*期$",line)
                     and not re.match(r"^\s*DOI\s*:", line, re.I))) for page in pages]
    return entry(j,vol,num,title,authors,pages,doi)


def law_items(path,vol,errors):
    pages = read_pdf(path)
    if "CCBY4.0" not in re.sub(r"\s+","",pages[1]):
        raise ValueError("license")
    toc = re.sub(r"\s*\n\s*", "\n", pages[2]).split("\n",1)[1]
    marks = list(re.finditer(r"(?m)^(.+?)\.{3,}\s*(\d+)$",toc))
    for mark,nxt in zip(marks,marks[1:]):
        authors = toc[mark.end():nxt.start()].strip()
        a,b = int(mark[2])+3,int(nxt[2])+3
        if not authors or "\n" in authors or not 4<=a<b<=len(pages):
            errors["ambiguous pagination"]+=1
            continue
        try:
            yield entry("law",vol,str(a+1),mark[1].strip(),authors,pages[a:b])
        except ValueError as exc:
            errors[str(exc)] += 1


def merge_editions(rows):
    """One candidate for reprints whose text differs only in minor edits."""
    grouped = defaultdict(list)
    for row in rows:
        group = grouped[compact(row["title"]), compact(row["authors"])]
        for earlier in group:
            def windows(text):
                s=compact(text)
                return {s[i:i+13] for i in range(len(s)-12)}
            old,new=windows(earlier["body"]),windows(row["body"])
            if old and len(old & new) >= .95*max(len(old),len(new)):
                earlier.setdefault("editions",[]).append({"number":row["number"],"doi":row["doi"]})
                break
        else:
            group.append(row)
    return [item for group in grouped.values() for item in group]


def build(root, dest, selected):
    errors = Counter()
    groups = defaultdict(list)
    for j in selected:
        if j=="law":
            for vol, name in LAW.items():
                path = root/(name.split("/")[-1]+".pdf")
                if path.exists():
                    groups[j,vol].extend(law_items(path,vol,errors))
            continue
        for path in sorted(root.glob(j+"-*-*.pdf")):
            try:
                item = journal_item(path)
                groups[j,item["volume"]].append(item)
            except (IndexError,StopIteration,ValueError,OSError,RuntimeError) as exc:
                errors[str(exc) or "metadata"]+=1
                print("skip",path.name,str(exc) or "metadata",flush=True)
    write_volumes(groups, dest)
    print("skipped",errors,flush=True)


def write_volumes(groups, dest):
    dest.mkdir(exist_ok=True,parents=True)
    for (j,vol),rows in sorted(groups.items()):
        if rows:
            rows=merge_editions(rows)
            path = dest/f"{j}-{vol}.json.gz"
            tmp = path.with_suffix(".part")
            tmp.write_bytes(gzip.compress(json.dumps(rows,ensure_ascii=False).encode(),mtime=0))
            tmp.replace(path)
            print(j,vol,len(rows),flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("root",type=Path)
    parser.add_argument("journal",nargs="+",choices=sorted(set(JOURNALS)-{"ccl"}-set(PMC_JOURNALS)))
    parser.add_argument("--dest",type=Path,default=DEST)
    args=parser.parse_args()
    build(args.root,args.dest,args.journal)
