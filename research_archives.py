"""Chinese preprint and institutional records. Never treat abstracts as full texts."""
from functools import lru_cache
import gzip
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

from openalex_zh import plain, reconstruct
from source_identity import canonical_doi, fold, text_key

CX = "ChinaXiv"
CAMPUS = "高校机构库（OpenAlex）"
NTU = "台湾大学学术典藏"
SOURCES = {
    "S4406923049": ("兰州大学", "262010"),
    "S4306400205": ("香港理工大学", "10397"),
    "S4406922698": ("淡江大学", "987654321"),
    "S7407064280": ("中兴大学", "11455"),
}
CACHE = Path(__file__).resolve().parent / ".journal-cache" / "research-archives.gz"
CXID = r"20[0-9]{2}(?:0[1-9]|1[0-2])\.[0-9]{5}(?:v[1-9]\d*)?"


def cx_id(query):
    found = re.fullmatch(r"(?:(?:https?://(?:www\.)?chinaxiv\.org/abs/)|(?:chinaxiv\s*:\s*)|"
                         r"(?:(?:https?://doi.org/|doi:\s*)?10\.12074/))?("+CXID+r")/?", fold(query))
    return found[1] if found else ""


def china_article(raw, requested):
    from academic_db import Record
    fields = dict(re.findall(r'<input[^>]*name="(title|csoaid|version)"[^>]*value="([^"]+)"', raw))
    uid = fields.get("csoaid","").lower()
    version = fields.get("version","")
    if not re.fullmatch(CXID,uid) or not re.fullmatch("[1-9][0-9]*", version):
        return None
    identifier = uid+"v"+version
    title = plain(fields.get("title",""))
    match = re.search(r"<b>\s*摘要\s*[:：]\s*</b>(.*?)</div>",raw,re.S)
    if not match or not title or requested not in (uid,identifier) or re.search("已撤稿|已撤回|被撤回",title):
        return None
    abstract = plain(match[1])
    if len(abstract)<40 or len(abstract)>12000:
        return None
    doi = next((d for d in re.findall(r"(?i)DOI:\s*(10\.12074/[\d.v]+)",raw)
                if cx_id(d) in (uid, identifier)), "")
    return Record(CX,identifier,title,"https://chinaxiv.org/abs/"+identifier,
                  abstract,canonical_doi(doi))


def university(work):
    """Resolve to a known repository handle, never to a third-party PDF URL."""
    from academic_db import Record
    if work.get("is_retracted"):
        return None
    try:
        abstract = reconstruct(work["abstract_inverted_index"])
    except (KeyError,TypeError,ValueError,AttributeError):
        return None
    uid = (work.get("id") or "").split("/")[-1]
    title = plain(work.get("title") or "")
    if not title or not re.fullmatch("W[0-9]+",uid) or not 65<=len(abstract)<=15000:
        return None
    if len(re.findall("[一-鿿]",abstract)) < 40 or "�" in abstract:
        return None
    for loc in work.get("locations") or []:
        key = ((loc.get("source") or {}).get("id") or "").split("/")[-1]
        if key not in SOURCES:
            continue
        name,prefix=SOURCES[key]
        path=urlsplit(loc.get("landing_page_url") or "").path
        match=re.fullmatch(r"(?:/dspace)?(?:/handle)?/("+prefix+r"/[0-9]+)/?",path)
        if match:
            handle=match[1]
            return Record(CAMPUS,uid,name+" · "+title,"https://hdl.handle.net/"+handle,
                          abstract, canonical_doi(work.get("doi")))
    return None


def ntu_results(payload):
    from academic_db import Record
    for row in payload["_embedded"]["searchResult"]["_embedded"].get("objects",[]):
        obj=row["_embedded"]["indexableObject"]
        handle=obj.get("handle") or ""
        if not re.fullmatch(r"123456789/[0-9]+",handle) or not obj.get("name"):
            continue
        meta=obj.get("metadata") or {}
        abstracts=[plain(a.get("value")) for a in meta.get("dc.description.abstract",[]) if a.get("value")]
        body=max(abstracts,key=lambda a:len(re.findall("[一-鿿]",a)),default="")
        if not 50<=len(body)<=15000 or len(re.findall("[一-鿿]",body))<30:
            continue
        doi=next((canonical_doi(d["value"]) for d in meta.get("dc.identifier.doi",[]) if d.get("value")), "")
        yield Record(NTU,handle,plain(obj["name"]),"https://scholars.lib.ntu.edu.tw/handle/"+handle,body,doi)


def snapshot():
    try:
        stat=CACHE.stat()
        return (str(CACHE),stat.st_size,stat.st_mtime_ns)
    except OSError:
        return None


@lru_cache(maxsize=1)
def inventory(stamp):
    from academic_db import Record
    if not stamp:
        return ()
    try:
        items=json.loads(gzip.decompress(CACHE.read_bytes()))
        return tuple(Record(*r) for r in items if isinstance(r,list) and len(r)==6 and
                     all(isinstance(x,str) for x in r) and (
                         (r[0]==CX and cx_id(r[1]) and r[3]=="https://chinaxiv.org/abs/"+r[1]) or
                         (r[0]==CAMPUS and re.fullmatch(r"https://hdl\.handle\.net/\d+/\d+",r[3]))))
    except (ValueError,OSError,EOFError,TypeError):
        return ()


def local(provider,query):
    q=fold(query)
    words=re.findall(r"[\w-]{2,}",q)
    exact=cx_id(q) if provider==CX else ""
    hits=[]
    for rec in inventory(snapshot()):
        if rec.provider!=provider:
            continue
        if q in (fold(rec.identifier),fold(rec.url),rec.doi) or (exact and rec.identifier.split("v")[0]==exact):
            return [rec]
        if exact:
            continue
        title=fold(rec.title)
        score=sum(5 if w in title else 1 if w in fold(rec.abstract) else 0 for w in words)
        if score:
            hits.append((score,rec))
    return [r for _,r in sorted(hits,key=lambda t:-t[0])[:12]]


def search(provider,query):
    from academic_db import api_json, fetch
    query=query.strip()
    if not query:
        return []
    saved=local(provider,query) if provider!=NTU else []
    if provider==CX:
        uid=cx_id(query)
        if not uid or saved:
            return saved
        raw=fetch(uid,"https://chinaxiv.org/abs/",CX)
        item=china_article(raw.decode("utf8","replace"),uid)
        if not item:
            raise ValueError("未取得与编号对应的 ChinaXiv 摘要")
        return [item]
    if provider==NTU:
        words=re.findall(r"[\w]{2,}",query)
        if not words:
            return []
        params={"query":"dc.description.abstract:"+words[0][:64],"size":24,"dsoType":"item"}
        payload=api_json("https://scholars.lib.ntu.edu.tw/server/api/discover/search/objects",params,provider)
        return list(ntu_results(payload))[:12]
    if len(saved)>=12:
        return saved
    params={"search":query,"filter":"language:zh,has_abstract:true,is_retracted:false,locations.source.id:"+"|".join(SOURCES),
            "select":"id,title,doi,locations,abstract_inverted_index,is_retracted","per_page":25}
    try:
        data=api_json("https://api.openalex.org/works",params,provider)
        online=[r for w in data["results"] if (r:=university(w))]
    except (OSError,ValueError,KeyError):
        if saved:
            return saved
        raise
    combined={}
    for r in saved+online:
        combined.setdefault(r.doi or r.url,r)
    return list(combined.values())[:12]


def build(folder,output):
    """Read previously downloaded public metadata only. No manuscript input."""
    records=[]
    seen=set()
    def add(r):
        if not r:
            return
        keys={r.url,text_key(r.abstract)}
        if r.doi:
            keys.add(r.doi)
        if keys.isdisjoint(seen):
            seen.update(keys)
            records.append([r.provider,r.identifier,r.title,r.url,r.abstract,r.doi])
    for f in sorted((folder/"cxitems").glob("*.html")):
        add(china_article(f.read_text("utf8"),f.stem))
    for f in sorted((folder/"campus").glob("*.json")):
        for work in json.loads(f.read_bytes())["results"]:
            add(university(work))
    if not records:
        raise ValueError("未取得资料")
    output.parent.mkdir(exist_ok=True,parents=True)
    tmp=output.with_suffix(".part")
    tmp.write_bytes(gzip.compress(json.dumps(records,ensure_ascii=False).encode(),mtime=0))
    tmp.replace(output)
    return len(records)
