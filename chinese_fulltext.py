"""Read-only, local Chinese paper index. Fingerprints retrieve candidates, never set a rate."""
import chinese_journals as journals
import research_archives as archives
from functools import lru_cache
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import threading
import zlib
from zipfile import BadZipFile

import numpy as np

from paper_match import normalize
from chinese_sources import JOURNALS, LICENSE, LICENSE_3, PMC_JOURNALS, article_url, identifier, valid_source
from source_identity import canonical_doi, canonical_url, fold, groups, text_key

PROVIDER = "中文开放论文全文"
ROOT = Path(__file__).resolve().parent / ".chinese-text"
LOCK = threading.Lock()
K = 13


def stamp():
    try:
        with os.scandir(ROOT) as files:
            return tuple(sorted((Path(p.path), p.stat().st_size, p.stat().st_mtime_ns)
                                for p in files if p.name.endswith(".json.gz") and p.is_file()))
    except FileNotFoundError:
        return ()


def editions(row):
    """Generate only registered article links, including alternate editions."""
    journal = row.get("journal", "ccl")
    yield (identifier(row), row["url"], canonical_doi(row.get("doi")))
    for alt in row.get("editions", []):
        url = article_url(journal, row["volume"], alt["number"])
        yield (identifier(dict(row, url=url, number=alt["number"])), url, canonical_doi(alt["doi"]))


def publication_keys(row):
    for _, url, doi in editions(row):
        yield ("url", canonical_url(url))
        if doi:
            yield ("doi", doi)


def save_catalog(rows):
    """Cache costly Unicode transforms for public records only, by verified body digest."""
    target = ROOT / "catalog-v1.gz"
    tmp = target.with_suffix(".part")
    with gzip.open(tmp, "wt", encoding="utf8", compresslevel=1) as stream:
        for row in rows:
            stream.write(f"{row['sha256']} {row['_body_key']} {_compact(row['body'])}\n")
    tmp.replace(target)


def _read_catalog():
    try:
        result = {}
        with gzip.open(ROOT / "catalog-v1.gz", "rt", encoding="utf8") as stream:
            for line in stream:
                digest, key, compact = line.rstrip("\n").split(" ", 2)
                if not re.fullmatch("[0-9a-f]{64}", digest) or not re.fullmatch("[0-9a-f]{64}", key):
                    return {}
                result[digest] = (key, compact)
        return result
    except (OSError, ValueError, EOFError, zlib.error):
        return {}


@lru_cache(maxsize=1)
def _load(files):
    rows, rejected = [], 0
    catalog = _read_catalog() if files else {}
    for path,_,_ in files:
        try:
            records=json.loads(gzip.decompress(path.read_bytes()))
            if not isinstance(records,list):
                raise ValueError()
        except (OSError,ValueError,EOFError):
            rejected+=1
            continue
        for r in records:
            try:
                digest=hashlib.sha256(r["body"].encode()).hexdigest()
                if (not valid_source(r) or digest!=r["sha256"]
                    or not r["title"] or not r["authors"] or not r["volume"]
                    or not 1200<=len(r["body"])<=200000):
                    raise ValueError()
                r["_keys"] = tuple(publication_keys(r))
                if digest in catalog:
                    r["_body_key"], r["_compact"] = catalog[digest]
                else:
                    r["_body_key"] = text_key(r["body"])
                    r.pop("_compact", None)
                rows.append(r)
            except (AttributeError,KeyError,TypeError,ValueError):
                rejected+=1
    unique = []
    for group in groups(rows, lambda r: (*r["_keys"], ("body", r["_body_key"]))):
        best = group[0] if len(group)==1 else max(group, key=lambda r: (
            len("".join(r["body"].split())), bool(canonical_doi(r.get("doi")))))
        best["_keys"] = tuple(dict.fromkeys(k for r in group for k in r["_keys"]))
        best["_versions"] = tuple(dict.fromkeys(
            (uid, url, doi, r["title"], r["authors"], r.get("journal", "ccl"))
            for r in [best, *(item for item in group if item is not best)]
            for uid, url, doi in editions(r)))
        unique.append(best)
    return unique, rejected


def inventory():
    return _load(stamp())


def record(row):
    from academic_db import Record
    key=row.get("journal","ccl")
    journal=JOURNALS[key][1]
    version = "3.0" if row.get("license")==LICENSE_3 else "4.0"
    origin = "PMC XML 提取文本" if key in PMC_JOURNALS else "PDF 提取文本"
    return Record(PROVIDER,identifier(row),row["title"],row["url"],full_text=row["body"],aliases=row.get("_keys", ()),
                  doi=row.get("doi",""), attribution=f"{row['authors']} · {journal} · {row['volume']} · CC BY {version} · {origin}")


def _compact(text):
    return re.sub(r"[\W_]+", "", fold(text))


@lru_cache(maxsize=1)
def _lookup(files):
    lookup = {}
    for row in _load(files)[0]:
        for uid, url, doi, *_ in row["_versions"]:
            lookup["id", fold(uid)] = row
            lookup["url", canonical_url(url)] = row
            if doi:
                lookup["doi", doi] = row
    return lookup


@lru_cache(maxsize=1)
def _catalog(files):
    entries = []
    for row in _load(files)[0]:
        metadata = []
        for _, _, _, title, authors, journal in row["_versions"]:
            field, name = JOURNALS[journal]
            metadata.append((field, name, _compact(title), _compact(authors), _compact(name) + " " + _compact(field)))
        entries.append((row, metadata, row.get("_compact") or _compact(row["body"])))
    return entries


def search_rows(query, *, field="", journal="", require_all=False):
    """Rank explicit identifiers, full titles, then combinations of metadata and text."""
    files = stamp()
    q = fold(query)
    doi, url = canonical_doi(query), canonical_url(query)
    exact = ("doi", doi) if doi else ("url", url) if url else ("id", q)
    target = _lookup(files).get(exact)
    if target:
        for *_, key in target["_versions"]:
            subject, name = JOURNALS[key]
            if (not field or field == subject) and (not journal or journal == name):
                return [target]
        return []
    if doi or url:
        return []
    phrase = _compact(q)
    terms = list(dict.fromkeys(re.findall(r"[^\W_]+", q)))
    if not terms:
        return []
    results = []
    for row, versions, body in _catalog(files):
        best = 0
        for subject, name, title, authors, publication in versions:
            if (field and field != subject) or (journal and journal != name):
                continue
            if phrase == title:
                best = 10000
                break
            weights = [18 if t in title else 14 if t in authors else 10 if t in publication
                       else 2 if t in body else 0 for t in terms]
            if require_all and not all(weights):
                continue
            score = sum(weights) + 40 * sum(bool(w) for w in weights)
            if phrase in title:
                score += 180
            elif phrase in authors or phrase in publication:
                score += 100
            elif phrase in body:
                score += 30
            best = max(score, best)
        if best:
            results.append((best, row))
    return [row for _, row in sorted(results, key=lambda pair: -pair[0])]


def search(query, limit=12):
    return [record(row) for row in search_rows(query)[:limit]]


def snippet(text, query, size=300):
    """Show the longest matching phrase in context without rendering paper markup."""
    normalized, offsets = normalize(text)
    terms = [_compact(query), *sorted(re.findall(r"[^\W_]+", fold(query)), key=len, reverse=True)]
    for term in terms:
        if term and (pos := normalized.find(term)) >= 0:
            start = max(0, min(offsets[pos] - size // 3, len(text) - size))
            break
    else:
        start = 0
    return ("…" if start else "") + text[start:start+size] + ("…" if start+size < len(text) else "")


def fingerprints(text):
    """Every overlapping 13-character window, using the matcher's exact normalization."""
    code=np.frombuffer(normalize(text)[0].encode("utf-32-le"),dtype="<u4")
    n=len(code)-K+1
    if n<=0:
        return np.empty(0,dtype=np.uint64)
    values=np.zeros(n,dtype=np.uint64)
    for i in range(K):
        values*=1000003
        values+=code[i:i+n]
    return np.unique(values)


class TextIndex:
    """Sorted postings for distinct windows in each document, built once per corpus."""
    def __init__(self, texts):
        # Build one document at a time instead of retaining all per-document
        # arrays alongside the combined index. One character gives at most one key.
        texts=list(texts)
        self.count=len(texts)
        flat=np.empty(sum(map(len,texts)),dtype=np.uint64)
        sizes=[]
        pos=0
        for text in texts:
            vector=fingerprints(text)
            sizes.append(len(vector))
            flat[pos:pos+len(vector)]=vector
            pos+=len(vector)
        flat.resize(pos,refcheck=False)
        order=flat.argsort()
        self.keys=np.empty_like(flat)
        self.docs=np.empty(pos,dtype=np.int32)
        ids=np.repeat(np.arange(self.count,dtype=np.int32),sizes)
        for start in range(0,pos,500_000):
            block=slice(start,start+500_000)
            self.keys[block]=flat[order[block]]
            self.docs[block]=ids[order[block]]

    def top(self,keys,limit=None):
        if not len(keys) or not len(self.keys):
            return [],0
        starts=self.keys.searchsorted(keys)
        ends=self.keys.searchsorted(keys,side="right")
        matched=starts<ends
        # Expand only the posting ranges that intersect the manuscript.
        n=ends[matched]-starts[matched]
        if not len(n):
            return [],0
        # Large manuscripts can have many postings. Bound intermediate arrays,
        # but keep all documents that share at least one fingerprint.
        counts=np.zeros(self.count,dtype=np.int64)
        first=starts[matched]
        for left in range(0,len(n),1024):
            sizes=n[left:left+1024]
            positions=np.repeat(first[left:left+1024]-np.cumsum(sizes)+sizes,sizes)+np.arange(sizes.sum())
            counts+=np.bincount(self.docs[positions],minlength=self.count)
        found=np.flatnonzero(counts)
        return found[np.argsort(-counts[found],kind="stable")[:limit]],len(found)


def prepared(texts, name, *, save=False):
    """Precompute only the public library, never a query. Ignore stale or damaged indexes."""
    digest=hashlib.sha256(f"v2-width-{K}".encode())
    for t in texts:
        digest.update(hashlib.sha256(t.encode()).digest())
    target=ROOT/(name+".npz")
    if not save and target.is_file():
        try:
            with np.load(target,allow_pickle=False) as data:
                if data["digest"].item()==digest.hexdigest():
                    result=TextIndex.__new__(TextIndex)
                    result.keys,result.docs=data["keys"],data["docs"]
                    result.count=len(texts)
                    if result.keys.shape==result.docs.shape and result.keys.ndim==1:
                        return result
        except (OSError,ValueError,KeyError,EOFError,BadZipFile):
            pass
    result=TextIndex(texts)
    if save and texts:
        tmp=target.with_suffix(".part")
        with tmp.open("wb") as f:
            np.savez(f,keys=result.keys,docs=result.docs,digest=digest.hexdigest())
        tmp.replace(target)
    return result


@lru_cache(maxsize=1)
def _index(files):
    records,rejected=_load(files)
    return records,rejected,prepared([r["body"] for r in records],"papers")


@lru_cache(maxsize=1)
def _abstracts(stamp):
    docs=list(journals.inventory()[0].items())
    return docs,prepared([row[-1] for _,row in docs],"abstracts")


@lru_cache(maxsize=1)
def _archives(stamp):
    records=archives.inventory(stamp)
    return records,prepared([r.abstract for r in records],"archives")


def _public_indexes():
    # Serialize cold loads across sessions. Recheck the inventory stamps even
    # after preload so a newly installed batch is visible to the next lookup.
    with LOCK:
        files = stamp()
        return (files, _index(files), _abstracts(journals.index_stamp()),
                _archives(archives.snapshot()))


def _preload():
    try:
        _public_indexes()
        journals.prepare_keywords(journals.index_stamp())
    except (OSError, ValueError, MemoryError):
        # Optional warmup. A normal search retries and reports a missing index.
        pass


_warm_lock = threading.Lock()
_warm_thread = None


def warm_public_indexes():
    """Once per server, preload installed public data only, without a query."""
    global _warm_thread
    with _warm_lock:
        if _warm_thread is None and all((ROOT/(name+".npz")).is_file()
                                        for name in ("papers","abstracts","archives")):
            _warm_thread = threading.Thread(target=_preload, name="public-index", daemon=True)
            _warm_thread.start()


def candidates(paper, *, deep=False, topic=""):
    """Only topic expansion is limited. Verify every fingerprint candidate."""
    from academic_db import Record
    keys=fingerprints(paper)
    if not keys.size:
        return [],"中文全文索引 · 正文不足 13 个有效字符。"
    files,(rows,rejected,full),(docs,abstracts),(archive,archive_idx) = _public_indexes()
    ids,hits=full.top(keys)
    selected=[record(rows[i]) for i in ids]
    # A cited DOI or PMCID can identify a work even when the title was paraphrased.
    seen={item.url for item in selected}
    folded = fold(paper)
    cited = {canonical_doi(raw) for raw in re.findall(r"10\.\d{4,9}/[-._;()/:a-z0-9]+", folded)}
    pmcids = set(re.findall(r"(?<![a-z0-9])pmc[1-9][0-9]{3,10}(?![a-z0-9])", folded))
    references = [("doi", doi) for doi in sorted(cited)] + [("id", uid) for uid in sorted(pmcids)]
    for ref in references:
        row = _lookup(files).get(ref)
        if row and row["url"] not in seen:
            selected.append(record(row))
            seen.add(row["url"])
    by_reference = len(selected) - hits
    reference_type = "DOI 或 PMCID" if pmcids and cited else "PMCID" if pmcids else "DOI"
    # Also retrieve on-topic texts for near matches even with no literal overlap.
    count=len(selected)
    if terms:=re.findall(r"[一-鿿]{3,}",topic):
        for rec in search(" ".join(terms),8 if deep else 4):
            if rec.url not in seen:
                selected.append(rec)
    extra=len(selected)-count
    ids,abstract_hits=abstracts.top(keys)
    chosen = dict(docs[i] for i in ids)
    if cited:
        available = journals.inventory()[0]
        for doi in sorted(cited):
            if doi in available and ("doi", doi) not in _lookup(files):
                chosen.setdefault(doi, available[doi])
    for doi,(journal,year,issue,title,text) in chosen.items():
        selected.append(Record(journals.PROVIDER,doi,journals.article_label(journal,year,issue,title),
                               "https://doi.org/"+doi,text,doi))
    note=(f"中文索引初筛 · {full.count:,} 篇全文、{abstracts.count:,} 条摘要。"
          f"连续 {K} 字指纹候选分别为 {hits} 篇和 {abstract_hits} 条，"
          f"全部进入去重与比对流程，另按 {reference_type} 补选 {by_reference} 篇全文、{len(chosen)-abstract_hits} 条摘要，"
          f"按主题补选 {extra} 篇全文。")
    if archive:
        ids,_=archive_idx.top(keys)
        chosen_archive=set(map(int, ids))
        cxids=set(re.findall(r"(?:chinaxiv\s*:\s*|chinaxiv\.org/abs/|10\.12074/)("+archives.CXID+r")",folded))
        if cxids or cited:
            for pos,r in enumerate(archive):
                if ((r.doi and r.doi in cited) or (r.provider==archives.CX and
                        (r.identifier in cxids or r.identifier.split("v")[0] in cxids))):
                    chosen_archive.add(pos)
        selected.extend(archive[pos] for pos in sorted(chosen_archive))
        note+=f" 另筛查 {len(archive):,} 条预印本和高校机构库摘要，选入 {len(chosen_archive)} 条候选。"
    if rejected:
        note+=f"校验失败的文件或记录 {rejected} 项，已跳过。"
    return selected,note


if __name__=="__main__":
    ROOT.mkdir(exist_ok=True)
    save_catalog(inventory()[0])
    prepared([r.abstract for r in archives.inventory(archives.snapshot())],"archives",save=True)
    for name,texts in [("papers",[r["body"] for r in inventory()[0]]),
                       ("abstracts",[r[-1] for r in journals.inventory()[0].values()])]:
        print(name,prepared(texts,name,save=True).count,flush=True)
    from fulltext_windows import save
    print("windows",save(inventory()[0],ROOT/"windows.npz"),flush=True)

