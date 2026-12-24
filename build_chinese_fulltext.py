"""Build the optional local Chinese paper corpus from ACL Anthology volume + BibTeX pairs.

Usage: python build_chinese_fulltext.py <directory with 2024.ccl-1.pdf and 2024.ccl-1.bib ...>
Build-only dependency: pypdfium2. No network calls. Files stay outside the web static directory.
"""
import argparse
from collections import Counter
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import unicodedata

DEST = Path(__file__).resolve().parent / ".chinese-text"
LICENSE = "https://creativecommons.org/licenses/by/4.0/"


def references(bib, volume):
    for entry in bib.split("@inproceedings{")[1:]:
        fields = dict(re.findall(r'(?ms)^\s*(\w+)\s*=\s*"(.*?)"\s*,?\s*$', entry))
        link = fields.get("url", "")
        span = re.fullmatch(r"(\d+)--(\d+)", fields.get("pages",""))
        if not span or not re.fullmatch(r"https://aclanthology.org/"+re.escape(volume)+r"\.\d+/",link):
            continue
        title = fields.get("title","").replace("{","").replace("}","").strip()
        authors = " ".join(fields.get("author","").split())
        yield int(span[1]),int(span[2]),title,authors,link


def compact(text):
    return "".join(c for c in unicodedata.normalize("NFKC",text).lower() if c.isalnum())


def extract(pages, title):
    pages = [unicodedata.normalize("NFKC",p) for p in pages]
    if not pages or any(not p.strip() for p in pages):
        raise ValueError("empty page")
    if compact(title)[:11] not in compact(pages[0][:500]):
        raise ValueError("title mismatch")
    notice = re.sub(r"\s+","", "".join(pages[:3])).lower()
    if "creativecommonsattribution4.0international" not in notice and "creativecommons.org/licenses/by/4.0" not in notice:
        raise ValueError("unconfirmed license")
    clean=[]
    for page in pages:
        for line in page.splitlines():
            line=line.strip()
            if not line or re.match(r"^(计算语言学|CCL\s*20\d\d|\d{1,4})$",line):
                continue
            if re.search(r"中国计算语言学大会论文集|中国中文信息学会计算语言学专业委员会|Creative Commons|^©|^卷\d+:|@|creativecommons.org",line,re.I):
                continue
            clean.append(line)
    text="\n".join(clean)
    start=re.search(r"(?m)^(?:摘\s*要\s*[:：]?|1[.、]?\s*(?:引\s*言|绪\s*论|介\s*绍))",text[:1800])
    if not start:
        raise ValueError("body start")
    text=text[start.start():]
    refs=re.search(r"(?im)^(?:参\s*考\s*文\s*献|references)\s*$",text)
    if refs:
        text=text[:refs.start()]
    if len(re.findall(r"[一-鿿]",text)) < 1200 or len(text)>200000 or text.count("\ufffd")>len(text)*.01:
        raise ValueError("short or damaged")
    return text.strip()


def ccl_2021_page(page):
    """Fix the displaced ASCII mapping in Computer Modern runs only, never in Chinese fonts."""
    import ctypes
    import pypdfium2.raw as raw
    tp=page.get_textpage()
    try:
        original=tp.get_text_bounded()
        if not re.search(r"[\u5220-\u527e]{4,}", original):
            return original
        name=ctypes.create_string_buffer(256)
        chars=[]
        for i in range(tp.count_chars()):
            code=raw.FPDFText_GetUnicode(tp,i)
            if (0x5220<=code<=0x527e and raw.FPDFText_GetFontInfo(tp,i,name,256,None)
                    and name.value.startswith(b"CM")):
                code-=0x5200
            if code:
                chars.append(chr(code))
        return "".join(chars)
    finally:
        tp.close()


def build_individual(path, dest):
    """Join a single-paper PDF with its own ACL URL, pagination and title."""
    import pypdfium2 as pdf
    rows=[]
    skipped=Counter()
    for a,b,title,authors,url in references(path.read_text("utf8"),path.stem):
        filename=path.parent/(url.rstrip("/").split("/")[-1]+".pdf")
        if not filename.exists() or not re.search("[一-鿿]",title) or not authors:
            continue
        doc=pdf.PdfDocument(str(filename))
        try:
            if len(doc)!=b-a+1 or not 3<=len(doc)<=50:
                raise ValueError("pagination")
            pages=[]
            for i in range(len(doc)):
                page=doc[i]
                try:
                    pages.append(ccl_2021_page(page) if path.stem=="2021.ccl-1"
                                 else page.get_textpage().get_text_bounded())
                finally:
                    page.close()
            body=extract(pages,title)
            if re.search(r"[\u5220-\u527e]{5,}|[\ufffd]{3,}|@",body):
                raise ValueError("damaged")
            rows.append(dict(title=title,authors=authors,url=url,volume=path.stem,pages=[a,b],
                             license=LICENSE,body=body,sha256=hashlib.sha256(body.encode()).hexdigest()))
        except ValueError as exc:
            skipped[str(exc)]+=1
        finally:
            doc.close()
    if rows:
        dest.mkdir(parents=True,exist_ok=True)
        output=dest/(path.stem+".json.gz")
        tmp=output.with_suffix(".part")
        tmp.write_bytes(gzip.compress(json.dumps(rows,ensure_ascii=False).encode(),mtime=0))
        tmp.replace(output)
    print(path.stem,len(rows),skipped)


def build(path):
    import pypdfium2 as pdf
    volume=path.stem
    rows=list(references(path.read_text("utf-8"),volume))
    doc=pdf.PdfDocument(str(path.with_suffix(".pdf")))
    try:
        offset=len(doc)-max(end for _,end,*_ in rows)
        if not 0<=offset<100:
            raise ValueError("volume pagination mismatch")
        def read(i):
            page=doc[i]
            try:
                return page.get_textpage().get_text_bounded()
            finally:
                page.close()
        counts=Counter()
        items=[]
        for a,b,title,authors,url in rows:
            if not re.search("[一-鿿]",title) or not authors or not 3<=b-a+1<=50:
                continue
            try:
                text=extract([read(i) for i in range(offset+a-1,offset+b)],title)
            except ValueError as exc:
                counts[str(exc)]+=1
                continue
            items.append(dict(title=title,authors=authors,url=url,volume=volume,pages=[a,b],
                              license=LICENSE,body=text,sha256=hashlib.sha256(text.encode()).hexdigest()))
        print(volume,len(items),sum(len(t["body"]) for t in items),dict(counts),flush=True)
        if items:
            DEST.mkdir(exist_ok=True)
            target=DEST/(volume+".json.gz")
            tmp=target.with_suffix(".part")
            tmp.write_bytes(gzip.compress(json.dumps(items,ensure_ascii=False).encode(),mtime=0))
            os.replace(tmp,target)
    finally:
        doc.close()


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("directory",type=Path)
    parser.add_argument("--force",action="store_true")
    parser.add_argument("--individual-dest",type=Path,
                        help="Read individual ACL PDFs with matching BibTeX in directory.")
    args=parser.parse_args()
    for path in sorted(args.directory.glob("*.ccl-*.bib"),reverse=True):
        if args.individual_dest:
            build_individual(path,args.individual_dest)
            continue
        if not path.with_suffix(".pdf").exists() or (not args.force and (DEST/(path.stem+".json.gz")).exists()):
            continue
        try:
            build(path)
        except Exception as exc:
            print(path.stem,exc,flush=True)
