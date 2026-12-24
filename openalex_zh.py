"""Opt-in OpenAlex harvest for Chinese journal abstracts. No manuscript input."""
import argparse
from collections import Counter
from datetime import date
import gzip
from html import unescape
import json
from pathlib import Path
import re
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from source_identity import canonical_doi, text_key

FILENAME = "openalex-zh.gz"
FILTER = ("language:zh,has_abstract:true,has_doi:true,type:article,"
          "primary_location.source.type:journal,locations.license:cc-by")
FIELDS = ("id,doi,title,language,primary_location,publication_year,primary_topic,"
          "abstract_inverted_index,authorships,is_retracted,biblio")
NAMES = {
    "S950076683": "物理学报",
    "S4210210811": "电子与信息学报",
    "S158389693": "岩石学报",
}


def fetch(folder, pages):
    """Public basic paging only. Keep raw data out of the site's runtime index."""
    if not 1 <= pages <= 100:
        raise ValueError("公开分页每次最多 100 页")
    folder.mkdir(parents=True, exist_ok=True)
    for i in range(pages):
        dest = folder / f"{i:03}.gz"
        if dest.is_file():
            continue
        query = urlencode(dict(filter=FILTER, select=FIELDS, page=i+1, per_page=100))
        req = Request("https://api.openalex.org/works?" + query,
                      headers={"User-Agent": "TruthLens/1.0 (OA journal metadata)"})
        with urlopen(req, timeout=35) as response:
            raw = response.read(12_000_001)
        if len(raw) > 12_000_000:
            raise ValueError("单页过大")
        records = json.loads(raw)["results"]
        if not records:
            break
        tmp = dest.with_suffix(".part")
        tmp.write_bytes(gzip.compress(raw, compresslevel=4))
        tmp.replace(dest)
        time.sleep(1)


def plain(value):
    return " ".join(unescape(re.sub(r"<[^>]{1,150}>", "", value or "")).split())


def reconstruct(index):
    """Keep word order and repeats. Never join across unknown positions."""
    tokens = {}
    for word, positions in index.items():
        for pos in positions:
            if not isinstance(pos, int) or not 0 <= pos < 8000 or pos in tokens:
                raise ValueError("invalid positions")
            tokens[pos] = word
    if not tokens or max(tokens) != len(tokens)-1:
        raise ValueError("invalid positions")
    return plain(" ".join(tokens[i] for i in range(len(tokens))))


def convert(work):
    loc = work["primary_location"]
    src = loc["source"]
    if (work.get("is_retracted") is not False or work.get("language") != "zh"
            or not loc.get("is_oa") or loc.get("license") != "cc-by"
            or loc.get("version") != "publishedVersion" or src.get("type") != "journal"
            or src.get("is_suspected_hijacked")):
        raise ValueError("scope or license")
    doi = canonical_doi(work["doi"])
    sid = src["id"].rsplit("/", 1)[-1]
    journal = NAMES.get(sid) or plain(src.get("display_name"))
    authors = [plain(a.get("raw_author_name") or (a.get("author") or {}).get("display_name"))
               for a in work["authorships"]]
    title = plain(work["title"])
    body = reconstruct(work["abstract_inverted_index"])
    item = dict(id=work["id"].rsplit("/", 1)[-1], doi=doi, journal=journal, source=sid,
                authors="、".join(a for a in authors if a), title=title, year=work["publication_year"],
                license="cc-by", abstract=body, digest=text_key(body))
    check(item)
    return item


def check(item):
    if (item["license"] != "cc-by" or not re.fullmatch(r"W\d+", item["id"])
            or not re.fullmatch(r"S\d+", item["source"])
            or not re.fullmatch(r"10\.\d{4,9}/[-._;()/:a-z0-9]+", item["doi"])
            or item["doi"].count("(") != item["doi"].count(")")
            or not 1800 <= item["year"] <= date.today().year
            or not 3 <= len(item["title"]) <= 500
            or not 1 <= len(item["authors"]) <= 2500 or not 1 <= len(item["journal"]) <= 250):
        raise ValueError("metadata")
    body = item["abstract"]
    if (not 80 <= len(body) <= 8000 or len(re.findall("[一-鿿]", body)) < max(60, len(body)*.3)
            or len(set(body)) < 30 or "�" in body or "@" in body or re.search(r"(?<!\d)1[3-9]\d{9}(?!\d)",body)
            or text_key(body) != item["digest"]):
        raise ValueError("abstract quality")


def build(folder, destination):
    stats, by_doi = Counter(), {}
    for page in sorted(folder.glob("[0-9][0-9][0-9].gz")):
        for raw in json.loads(gzip.decompress(page.read_bytes()))["results"]:
            stats["raw"] += 1
            try:
                item = convert(raw)
            except ValueError as error:
                stats[str(error)] += 1
                continue
            except (TypeError, AttributeError, KeyError, IndexError):
                stats["metadata"] += 1
                continue
            doi = item["doi"]
            if doi in by_doi:
                stats["same DOI"] += 1
                if len(by_doi[doi]["abstract"]) >= len(item["abstract"]):
                    continue
            by_doi[doi] = item
    if not by_doi:
        raise ValueError("没有通过校验的摘要")
    destination.mkdir(exist_ok=True, parents=True)
    tmp = destination/(FILENAME+".part")
    tmp.write_bytes(gzip.compress(json.dumps(list(by_doi.values()), ensure_ascii=False).encode(), mtime=0))
    tmp.replace(destination/FILENAME)
    print(len(by_doi), stats)


def read(path):
    if not path.is_file():
        return
    try:
        entries = json.loads(gzip.decompress(path.read_bytes()))
    except (ValueError, OSError, EOFError):
        return
    if not isinstance(entries, list):
        return
    for item in entries:
        try:
            check(item)
        except (ValueError, TypeError, KeyError, AttributeError):
            continue
        yield item


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--dest", type=Path, required=True, help="临时目录，核对后再部署")
    parser.add_argument("--fetch-pages", type=int, default=0)
    args = parser.parse_args()
    if args.fetch_pages:
        fetch(args.folder, args.fetch_pages)
    build(args.folder, args.dest)
