"""Import official PMC EFetch batches. Network access requires explicit --fetch."""
import argparse
from collections import Counter, defaultdict
import gzip
from hashlib import sha256
import json
from pathlib import Path
import re
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from xml.etree import ElementTree as ET

from build_chinese_journals import write_volumes
from chinese_sources import LICENSE, LICENSE_3, PMC_JOURNALS, article_url
from source_identity import canonical_doi


QUERY = "chinese[lang] AND cc by license[filter] NOT retracted publication[pt]"


def request(endpoint, **params):
    url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/" + endpoint
    req = Request(url + "?" + urlencode(dict(db="pmc", tool="TruthLens", **params)),
                  headers={"User-Agent": "TruthLens/1.0 (OA research index)"})
    time.sleep(0.8)
    with urlopen(req, timeout=65) as response:
        data = response.read(32_000_001)
    if len(data)>32_000_000:
        raise ValueError("PMC response too large")
    return data


def fetch(folder):
    """Freeze a list of IDs so resuming a download never shifts the page boundaries."""
    folder.mkdir(parents=True, exist_ok=True)
    manifest = folder/"ids.txt"
    if not manifest.exists():
        if any(folder.glob("*.xml.gz")):
            raise ValueError("请使用空目录或保留上次的 ids.txt")
        result = json.loads(request("esearch.fcgi", term=QUERY, retmode="json",
                                    retmax=9999))["esearchresult"]
        if len(result["idlist"]) != int(result["count"]) or not result["idlist"]:
            raise ValueError("请分年份检索或检查 PMC 返回的条目数")
        manifest.write_text("\n".join(result["idlist"]), encoding="ascii")
    ids = manifest.read_text("ascii").split()
    if not ids or any(not re.fullmatch("[1-9][0-9]*", uid) for uid in ids):
        raise ValueError("invalid PMC id")
    for start in range(0, len(ids), 48):
        path = folder/f"{start:04}.xml.gz"
        if path.exists():
            continue
        group = ids[start:start+48]
        xml = request("efetch.fcgi", id=",".join(group), retmode="xml")
        articles = ET.fromstring(xml).findall("article")
        received = {a.findtext("front/article-meta/article-id[@pub-id-type='pmcid']") for a in articles}
        if received != {"PMC"+uid for uid in group}:
            raise ValueError(f"incomplete PMC batch {start}")
        tmp = path.with_suffix(".part")
        tmp.write_bytes(gzip.compress(xml, compresslevel=2))
        tmp.replace(path)


def text(node):
    return " ".join("".join(node.itertext()).split()) if node is not None else ""


def authors(meta):
    names = []
    for author in meta.findall("contrib-group/contrib[@contrib-type='author']"):
        options = []
        for item in author.findall("name") + author.findall("name-alternatives/name"):
            parts = [text(item.find(tag)) for tag in ("surname", "given-names")]
            sep = "" if re.search("[一-鿿]", "".join(parts)) else " "
            options.append(sep.join(parts).strip())
        if not options:
            options = [text(author.find(tag)) for tag in ("collab", "string-name", "collab-alternatives/collab")]
        name = max(options, key=lambda s: (bool(re.search("[一-鿿]", s)), bool(s)))
        if not name or "@" in name:
            raise ValueError("author")
        if name not in names:
            names.append(name)
    if not names:
        raise ValueError("author")
    return "、".join(names)


def permission(meta):
    links = set()
    for lic in meta.findall("permissions/license"):
        refs = [text(n) for n in lic.findall("{*}license_ref")]
        refs.append(lic.get("{http://www.w3.org/1999/xlink}href", ""))
        refs.extend(re.findall(r'https?://creativecommons\.org/licenses/[\w.-]+/[\d.]+/', text(lic)))
        for ref in refs:
            if ref:
                links.add(re.sub("^http:", "https:", ref).rstrip("/") + "/")
    if len(links) != 1 or not links.issubset({LICENSE, LICENSE_3}):
        raise ValueError("license")
    return links.pop()


def paragraphs(node):
    # Read each content block once. Exclude references, supplementary files and notes.
    if node.tag in {"ref-list", "fn-group", "fn", "supplementary-material", "ack", "bio"}:
        return
    if node.tag in {"p", "title", "tr"}:
        line = " ".join(map(text, node)) if node.tag == "tr" else text(node)
        if line and "@" not in line:
            yield line
        return
    for child in node:
        yield from paragraphs(child)


def parse_article(article):
    if (article.get("article-type","").strip() not in {"research-article", "review-article",
                                                      "systematic-review", "case-report"}
            or article.get("{http://www.w3.org/XML/1998/namespace}lang") != "zh"):
        raise ValueError("type or language")
    front = article.find("front")
    if front is None or front.find("article-meta") is None:
        raise ValueError("front")
    journal = front.findtext("journal-meta/journal-id[@journal-id-type='pmc-domain']")
    if journal not in PMC_JOURNALS or front.findtext(
            "journal-meta/journal-id[@journal-id-type='nlm-ta']") != PMC_JOURNALS[journal]:
        raise ValueError("journal")
    meta = front.find("article-meta")
    if any("retract" in node.get("related-article-type", "") for node in meta.iter("related-article")):
        raise ValueError("retraction")
    license_url = permission(meta)
    number = meta.findtext("article-id[@pub-id-type='pmcid']", "")
    year = meta.findtext("pub-date[@pub-type='ppub']/year") or meta.findtext("pub-date/year")
    title = text(meta.find("title-group/article-title"))
    doi = canonical_doi(meta.findtext("article-id[@pub-id-type='doi']"))
    if not (re.fullmatch(r"PMC[1-9][0-9]+", number) and year and doi and re.search("[一-鿿]", title)):
        raise ValueError("metadata")
    number = number[3:]
    body = article.find("body")
    if body is None:
        raise ValueError("missing body")
    content = "\n".join(paragraphs(body))
    if len(re.findall("[一-鿿]", content)) < 1200 or len(content) > 200000 or "�" in content:
        raise ValueError("short or damaged")
    return dict(journal=journal, volume=year, number=number, title=title, authors=authors(meta),
                url=article_url(journal, year, number), doi=doi, license=license_url, body=content,
                sha256=sha256(content.encode()).hexdigest())


def build(folder, dest):
    groups = defaultdict(list)
    skipped = Counter()
    for path in sorted(folder.glob("*.xml.gz")):
        with gzip.open(path) as f:
            batch = ET.parse(f).getroot()
        for article in batch.findall("article"):
            try:
                row = parse_article(article)
                groups[row["journal"], row["volume"]].append(row)
            except ValueError as exc:
                skipped[str(exc)] += 1
    write_volumes(groups, dest)
    print("skipped", skipped)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("dest", type=Path)
    parser.add_argument("--fetch", action="store_true")
    args = parser.parse_args()
    if args.fetch:
        fetch(args.folder)
    build(args.folder, args.dest)
