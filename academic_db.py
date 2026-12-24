from dataclasses import dataclass, replace
from html import unescape
from html.parser import HTMLParser
from io import BytesIO
import json
import os
import re
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import Request, urlopen
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile

from plagiarism_skill import DOI
from chinese_journals import PROVIDER as CHINESE_JOURNALS, search as journal_records
import chinese_fulltext
import research_archives as archives
from source_identity import canonical_doi


API = "https://www.ebi.ac.uk/europepmc/webservices/rest/"


def fetch(path, base=API, provider="Europe PMC", *, payload=None, referer=None):
    headers = {"User-Agent": "TruthLens/1.0"}
    body = None
    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    if referer:
        headers["Referer"] = referer
    request = Request(base + path, data=body, headers=headers)
    try:
        with urlopen(request, timeout=25) as response:
            data = response.read(8_000_001)
    except OSError as error:
        raise ValueError(f"{provider} 连接失败或文献暂不可用，请稍后重试。") from error
    if len(data) > 8_000_000:
        raise ValueError("文献响应过大，请更换参考文献。")
    return data


def article_results(keywords):
    params = urlencode({"query": f"({keywords}) AND OPEN_ACCESS:Y AND IN_EPMC:Y",
                        "format": "json", "pageSize": 12})
    payload = json.loads(fetch("search?" + params))
    if "resultList" not in payload:
        raise ValueError("Europe PMC 未返回检索结果，请检查检索词。")
    return [item for item in payload["resultList"]["result"]
            if re.fullmatch(r"PMC[0-9]+", item.get("pmcid") or "")]


def search_articles(keywords):
    return {item["pmcid"]: item.get("title") or item["pmcid"] for item in article_results(keywords)}


def article_body(pmcid):
    if not re.fullmatch(r"PMC[0-9]+", pmcid):
        raise ValueError("无效的 Europe PMC 文献标识。")
    try:
        root = ET.fromstring(fetch(pmcid + "/fullTextXML"))
    except ET.ParseError as error:
        raise ValueError(f"{pmcid} 未返回可解析的全文。") from error
    body = root.find(".//{*}body")
    if body is None:
        raise ValueError(f"{pmcid} 没有可比对的正文。")
    text = "\n".join("".join(p.itertext()) for p in body.findall(".//{*}p")).strip()
    if not text:
        raise ValueError(f"{pmcid} 没有可比对的正文段落。")
    return text

@dataclass(frozen=True)
class Record:
    provider: str
    identifier: str
    title: str
    url: str
    abstract: str = ""
    doi: str = ""
    full_text: str = ""
    full_text_url: str = ""
    attribution: str = ""
    aliases: tuple = ()

    @property
    def kind(self):
        if self.provider == GUTENBERG:
            return BOOK_EXCERPT
        if self.full_text or self.full_text_url:
            return BODY_KINDS.get(self.provider, "全文")
        if self.provider in (OPENAIRE, ZENODO, FIGSHARE):
            return "摘要或简介"
        if self.provider in WIKIS:
            return WIKIS[self.provider][1]
        if self.provider == BANK:
            return "报告摘要"
        if self.provider in DATA_REPOSITORIES:
            return "数据集说明"
        if self.provider in THESIS_REPOSITORIES:
            return "学位论文摘要"
        if self.provider in TECHNICAL_REPOSITORIES:
            return "科研文献摘要"
        return "摘要" if self.abstract else "全文"

    @property
    def label(self):
        scope = "正文" if self.kind == "全文" else self.kind
        return f"{self.title} · {self.provider} {scope} · {self.identifier}"


BANK = "世界银行文献库"
DATAVERSE = "Harvard Dataverse"
LIBRARY = "中文维基文库"
ENCYCLOPEDIA = "中文维基百科"
TEXTBOOKS = "中文维基教科书"
EN_WIKISOURCE = "英语维基文库"
GUTENBERG = "古登堡计划"
GUTENBERG_SITE = "https://www.gutenberg.org"
GUTENBERG_MIRROR = "https://gutenberg.pglaf.org"
BOOK_EXCERPT = "图书正文节选"
WIKIS = {LIBRARY: ("zh.wikisource.org","文库原文节选"),
         ENCYCLOPEDIA: ("zh.wikipedia.org","百科条目节选"),
         TEXTBOOKS: ("zh.wikibooks.org","教材正文节选"),
         EN_WIKISOURCE: ("en.wikisource.org", "英文文库原文节选")}
CAMBRIDGE = "剑桥大学 Apollo"
EDINBURGH = "爱丁堡大学 ERA"
MIT = "MIT Open Scholarship"
WAIKATO = "怀卡托大学 Research Commons"
NASA = "NASA 技术报告库"
OSTI = "美国能源部 OSTI"
USGS = "美国地质调查局 USGS"
OPENAIRE = "OpenAIRE"
ZENODO = "Zenodo"
PLOS = "PLOS 开放期刊"
FEDERAL_REGISTER = "美国联邦公报"
FEDERAL_REGISTER_SITE = "https://www.federalregister.gov"
CHINA_LAW = "国家法律法规数据库"
CHINA_LAW_SITE = "https://flk.npc.gov.cn"
OPENREVIEW = "OpenReview"
INSPIRE = "INSPIRE HEP"
FIGSHARE = "Figshare"
PUBMED = "PubMed"
PKU_DATA = "北京大学开放研究数据平台"
DRYAD = "Dryad"
DATAVERSE_ENDPOINTS = {
    DATAVERSE: "https://dataverse.harvard.edu/api/search",
    PKU_DATA: "https://opendata.pku.edu.cn/api/search",
}
DATA_REPOSITORIES = (*DATAVERSE_ENDPOINTS, DRYAD)
BODY_KINDS = {PLOS: "期刊正文", FEDERAL_REGISTER: "政府公报正文", CHINA_LAW: "中国法律法规正文",
              "arXiv": "预印本正文"}
THESIS_REPOSITORIES = {
    CAMBRIDGE: ("https://api.repository.cam.ac.uk", "https://www.repository.cam.ac.uk"),
    EDINBURGH: ("https://era.ed.ac.uk", "https://era.ed.ac.uk"),
    MIT: ("https://dspace.mit.edu", "https://dspace.mit.edu"),
    WAIKATO: ("https://researchcommons.waikato.ac.nz", "https://researchcommons.waikato.ac.nz"),
}
TECHNICAL_REPOSITORIES = (NASA, OSTI, USGS)
CATALOGUES = (CHINESE_JOURNALS, archives.CX, archives.CAMPUS, archives.NTU,
              "OpenAlex", "DOAJ", "HAL", "ERIC", OPENAIRE, ZENODO, BANK, *DATA_REPOSITORIES,
              *THESIS_REPOSITORIES, *TECHNICAL_REPOSITORIES, INSPIRE, OPENREVIEW, FIGSHARE, PUBMED)
PROVIDERS = ("Crossref", "DataCite", "arXiv", "Europe PMC", PLOS, chinese_fulltext.PROVIDER, *CATALOGUES,
             CHINA_LAW, FEDERAL_REGISTER, GUTENBERG, *WIKIS)

SOURCE_DESCRIPTIONS = {
    archives.CX:"预印本摘要。关键词查本机样本，编号或 DOI 可在线补查单篇",
    archives.CAMPUS:"兰州大学、香港理工大学、淡江大学、中兴大学的机构库摘要",
    archives.NTU:"通过台湾大学机构库直接检索公开中文摘要",
    chinese_fulltext.PROVIDER:"本机已收录的跨学科中文论文正文，按逐字指纹筛查，学科与期刊见文献中心",
    CHINESE_JOURNALS:"本机已索引的部分期刊公开摘要，覆盖范围见文献中心",
    "Crossref":"跨学科出版物摘要", "DataCite":"论文与研究数据摘要", "arXiv":"理工科预印本开放 HTML 正文或摘要",
    "Europe PMC":"生命科学与医学开放全文", "OpenAlex":"中外跨学科研究摘要，中文关键词优先检索中文记录",
    "DOAJ":"开放获取期刊文章摘要", "HAL":"法国开放学术档案中的研究摘要",
    OPENAIRE:"跨学科期刊和机构知识库的摘要或简介",
    ZENODO:"开放论文、预印本、会议论文和研究报告简介",
    PLOS:"环境、社会及跨学科开放期刊的正文或摘要",
    FEDERAL_REGISTER:"美国联邦法规、公告和政策文件原文",
    CHINA_LAW:"中国公开法律、行政法规、地方性法规及司法解释的官方正文",
    "ERIC":"教育研究与教学文献摘要", BANK:"发展、经济与公共政策报告摘要",
    DATAVERSE:"社会科学与跨学科数据集公开说明",
    PKU_DATA:"中国社会调查、历史、经济和跨学科研究数据的公开说明",
    DRYAD:"生态、环境和跨学科研究数据的公开说明",
    CAMBRIDGE:"剑桥大学机构库中的学位论文摘要", EDINBURGH:"爱丁堡大学机构库中的学位论文摘要",
    MIT:"麻省理工学院学位论文摘要", WAIKATO:"新西兰怀卡托大学学位论文摘要",
    NASA:"航天、遥感及工程技术文献摘要", OSTI:"能源、材料与工程科研文献摘要",
    USGS:"地质、水资源与环境科研文献摘要",
    INSPIRE:"粒子物理、天体物理和相关领域论文摘要",
    OPENREVIEW:"公开的人工智能、机器学习和计算机科学论文摘要",
    FIGSHARE:"开放论文、学位论文、报告和数据集的研究说明",
    PUBMED:"医学、公共卫生和生命科学论文摘要",
    LIBRARY:"中文文献、典籍与公共文件的正文节选", ENCYCLOPEDIA:"中文百科条目节选",
    TEXTBOOKS:"中文开放教材正文节选",
    EN_WIKISOURCE:"英语典籍、文学和历史文献的原文节选",
    GUTENBERG:"公版文学、历史、哲学及社会科学著作的正文节选",
}


def clean(value):
    return " ".join(unescape(re.sub(r"</?[A-Za-z][^>]*>", " ", value or "")).split())


def api_json(endpoint, params, provider):
    payload = json.loads(fetch("?" + urlencode(params, doseq=True), endpoint, provider))
    if not isinstance(payload, dict) or "error" in payload:
        raise ValueError(f"{provider} 未返回可用的检索结果。")
    return payload


def first_text(value):
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list):
        return next((s.strip() for s in value if isinstance(s, str) and s.strip()), "")
    return ""


def catalogue_records(provider, keywords):
    """Yield identifier, title, landing page, comparable text and optional DOI."""
    if provider == CHINESE_JOURNALS:
        yield from journal_records(keywords)
        return
    if provider == "OpenAlex":
        endpoint = "https://api.openalex.org/works"
        params = {"search":keywords, "filter":"has_abstract:true", "per_page":12,
                  "select":"id,doi,title,abstract_inverted_index"}
        if os.environ.get("OPENALEX_API_KEY"):
            params["api_key"] = os.environ["OPENALEX_API_KEY"]
        prefers_chinese = bool(re.search(r"[\u3400-\u9fff]",keywords))
        results = []
        if prefers_chinese:
            chinese_params = {**params,"filter":"has_abstract:true,language:zh","corpus":"all"}
            results = api_json(endpoint, chinese_params, provider)["results"]
        if not results:
            results = api_json(endpoint, params, provider)["results"]
        for work in results:
            identifier = first_text(work.get("id")).rsplit("/",1)[-1]
            if not re.fullmatch(r"W\d+",identifier):
                continue
            positions = sorted((i,word) for word, offsets in (work.get("abstract_inverted_index") or {}).items()
                               for i in offsets if isinstance(i,int) and i >= 0)
            yield (identifier, work.get("title"), "https://openalex.org/"+identifier,
                   " ".join(word for _,word in positions), work.get("doi"))

    elif provider == "DOAJ":
        # Quotes keep user punctuation literal in the search expression.
        terms = " ".join('"' + token + '"' for token in re.findall(r"[\w-]+",keywords))
        if not terms:
            return
        data = api_json("https://doaj.org/api/search/articles/"+quote(terms,safe=""),
                        {"pageSize":12}, provider)
        for item in data["results"]:
            paper = item.get("bibjson") or {}
            uid = first_text(item.get("id"))
            doi = next((v.get("id") for v in paper.get("identifier",[]) if v.get("type")=="doi"),"")
            if uid:
                yield uid, paper.get("title"), "https://doaj.org/article/"+quote(uid,safe=""), paper.get("abstract"), doi

    elif provider == "HAL":
        tokens = re.findall(r"[\w-]+",keywords)
        if not tokens:
            return
        params = {"q":" AND ".join('"'+part+'"' for part in tokens), "fq":"abstract_s:[* TO *]",
                  "fl":"halId_s,title_s,abstract_s,zh_abstract_s,en_abstract_s,doiId_s", "rows":12, "wt":"json"}
        for item in api_json("https://api.archives-ouvertes.fr/search/",params,provider)["response"]["docs"]:
            uid = first_text(item.get("halId_s"))
            preferred = "zh_abstract_s" if re.search(r"[\u3400-\u9fff]",keywords) else "en_abstract_s"
            if uid:
                yield (uid, first_text(item.get("title_s")), "https://hal.science/"+quote(uid,safe=""),
                       first_text(item.get(preferred)) or first_text(item.get("abstract_s")), first_text(item.get("doiId_s")))

    elif provider == OPENAIRE:
        endpoint = "https://api.openaire.eu/graph/v4/research-products"
        params = {"search": keywords, "filter": "type:publication", "page_size": 20,
                  "select": "id,mainTitle,descriptions,pids"}
        for item in api_json(endpoint, params, provider)["results"]:
            uid = first_text(item.get("id"))
            doi = next((first_text(pid.get("value")) for pid in (item.get("pids") or [])
                        if isinstance(pid, dict) and pid.get("scheme") == "doi" and pid.get("value")), "")
            if uid:
                url = ("https://doi.org/" + quote(doi, safe="/") if doi
                       else f"{endpoint}/{quote(uid, safe='')}")
                yield uid, item.get("mainTitle"), url, item.get("descriptions"), doi

    elif provider == ZENODO:
        tokens = re.findall(r"[\w-]+", keywords)[:5]
        if not tokens:
            return
        terms = " AND ".join(f'"{token}"' for token in tokens)
        query = f"(metadata.title:({terms})^2 OR metadata.description:({terms})) AND resource_type.type:publication"
        data = api_json("https://zenodo.org/api/records", {"q": query, "size": 12}, provider)
        for item in data["hits"]["hits"]:
            uid = str(item.get("id") or "")
            metadata = item.get("metadata") or {}
            if uid.isdigit():
                yield (uid, metadata.get("title"), "https://zenodo.org/records/" + uid,
                       metadata.get("description"), metadata.get("doi"))

    elif provider == "ERIC":
        for item in api_json("https://api.ies.ed.gov/eric/", {"search":keywords,"format":"json","rows":12}, provider)["response"]["docs"]:
            uid = first_text(item.get("id"))
            if re.fullmatch(r"E[DJ]\d+",uid):
                yield uid, item.get("title"), "https://eric.ed.gov/?id="+uid, item.get("description"), ""

    elif provider == BANK:
        params = {"qterm":keywords, "format":"json", "rows":12, "fl":"id,display_title,abstracts,url"}
        documents = api_json("https://search.worldbank.org/api/v3/wds", params, provider).get("documents",{})
        for item in documents.values():
            if not isinstance(item,dict):
                continue
            uid, url = str(item.get("id") or ""), first_text(item.get("url"))
            abstract = item.get("abstracts")
            if isinstance(abstract,dict):
                abstract = abstract.get("cdata!")
            if uid and urlsplit(url).hostname in {"documents.worldbank.org","documents1.worldbank.org"}:
                yield uid, item.get("display_title"), url.replace("http://","https://",1), abstract, ""

    elif provider in DATAVERSE_ENDPOINTS:
        tokens = re.findall(r"[\w-]+",keywords)[:4]
        if not tokens:
            return
        phrase = " ".join(tokens)
        terms = f'"{phrase}"'
        if len(tokens)>1:
            all_terms = " AND ".join(f'"{token}"' for token in tokens)
            terms = f'("{phrase}")^4 OR ({all_terms})'
        params = {"q":terms, "type":"dataset", "per_page":12}
        data = api_json(DATAVERSE_ENDPOINTS[provider],params,provider)
        for item in data["data"]["items"]:
            uid = first_text(item.get("global_id")).removeprefix("doi:")
            if re.fullmatch(r"10\.\d{4,9}/[^\s?#]+",uid,re.I):
                url = "https://doi.org/"+quote(uid,safe="/")
                yield uid, item.get("name"), url, item.get("description"), uid

    elif provider == DRYAD:
        data = api_json("https://datadryad.org/api/v2/search", {"q": keywords, "per_page": 12}, provider)
        for item in data.get("_embedded", {}).get("stash:datasets", []):
            doi = first_text(item.get("identifier")).removeprefix("doi:")
            if re.fullmatch(r"10\.5061/[\w.-]+", doi, re.I):
                yield doi, item.get("title"), "https://doi.org/" + doi, item.get("abstract"), doi

    elif provider == INSPIRE:
        phrase = " ".join(re.findall(r"[\w-]+", keywords)[:8])
        if not phrase:
            return
        params = {"q": phrase, "size": 12, "fields": "titles,abstracts,dois"}
        response = api_json("https://inspirehep.net/api/literature", params, provider)
        for item in response["hits"]["hits"]:
            identifier = str(item.get("id") or "")
            metadata = item.get("metadata") or {}
            if identifier.isdigit():
                title = next((v.get("title") for v in metadata.get("titles", []) if v.get("title")), "")
                abstract = next((v.get("value") for v in metadata.get("abstracts", []) if v.get("value")), "")
                doi = next((v.get("value") for v in metadata.get("dois", []) if v.get("value")), "")
                yield identifier, title, "https://inspirehep.net/literature/" + identifier, abstract, doi

    elif provider == OPENREVIEW:
        params = {"term": keywords, "limit": 15, "content": "all"}
        response = api_json("https://api2.openreview.net/notes/search", params, provider)
        for note in response["notes"]:
            identifier = first_text(note.get("id"))
            if not re.fullmatch(r"[\w-]+", identifier) or note.get("forum") != identifier or "everyone" not in note.get("readers", []):
                continue
            content = note.get("content") or {}
            yield (identifier, (content.get("title") or {}).get("value"),
                   "https://openreview.net/forum?id=" + identifier,
                   (content.get("abstract") or {}).get("value"), "")

    elif provider == PUBMED:
        phrase = " ".join(re.findall(r"[\w-]+", keywords)[:8])
        if not phrase:
            return
        # Europe PMC's MED filter exposes PubMed's public abstracts in one request.
        query = " AND ".join(f'"{token}"' for token in phrase.split())
        params = {"query": f"({query}) AND SRC:MED AND HAS_ABSTRACT:Y",
                  "format": "json", "resultType": "core", "pageSize": 12}
        response = api_json(API + "search", params, provider)
        for item in response["resultList"]["result"]:
            identifier = first_text(item.get("pmid"))
            if identifier.isdigit():
                yield (identifier, item.get("title"), f"https://pubmed.ncbi.nlm.nih.gov/{identifier}/",
                       item.get("abstractText"), item.get("doi"))

    elif provider in THESIS_REPOSITORIES:
        yield from thesis_records(provider, keywords)

    elif provider == NASA:
        params = {"q":keywords, "page.size":12}
        for item in api_json("https://ntrs.nasa.gov/api/citations/search",params,provider)["results"]:
            uid = str(item.get("id") or "")
            if uid.isdigit():
                yield uid, item.get("title"), "https://ntrs.nasa.gov/citations/"+uid, item.get("abstract"), ""

    elif provider == OSTI:
        params = {"q":keywords, "rows":12}
        items = json.loads(fetch("?"+urlencode(params),"https://www.osti.gov/api/v1/records",provider))
        if not isinstance(items,list):
            raise ValueError(f"{provider} 未返回可用的检索结果。")
        for item in items:
            uid = str(item.get("osti_id") or "")
            if uid.isdigit():
                yield uid, item.get("title"), "https://www.osti.gov/biblio/"+uid, item.get("description"), item.get("doi")

    elif provider == USGS:
        params = {"q":keywords, "page_size":12}
        for item in api_json("https://pubs.usgs.gov/pubs-services/publication/",params,provider)["records"]:
            uid = first_text(item.get("indexId"))
            if uid:
                yield uid, item.get("title"), "https://pubs.usgs.gov/publication/"+quote(uid,safe=""), item.get("docAbstract"), item.get("doi")


def thesis_records(provider, keywords):
    api_host, site_host = THESIS_REPOSITORIES[provider]
    params = {"query":keywords, "size":20}
    if provider in (CAMBRIDGE, MIT):
        params["f.itemtype"] = "Thesis,equals"
    result = api_json(api_host+"/server/api/discover/search/objects",params,provider)
    objects = result["_embedded"]["searchResult"].get("_embedded",{}).get("objects",[])
    for obj in objects:
        item = obj.get("_embedded",{}).get("indexableObject") or {}
        uid = first_text(item.get("handle"))
        metadata = item.get("metadata") or {}
        types = {first_text(entry.get("value")).casefold() for entry in metadata.get("dc.type",[])}
        if not re.fullmatch(r"\d+(?:\.\d+)*/\d+",uid) or types.isdisjoint({"thesis","thesis or dissertation","doctoral thesis","master thesis"}):
            continue
        abstracts = metadata.get("dc.description.abstract",[])
        body = next((entry.get("value") for entry in abstracts if first_text(entry.get("value"))), "")
        doi = next((entry.get("value") for entry in metadata.get("dc.identifier.doi",[]) if entry.get("value")), "")
        yield uid, item.get("name"), site_host+"/handle/"+uid, body, doi

def wiki_search(provider, keywords):
    host, _ = WIKIS[provider]
    params = {"action":"query","generator":"search","gsrsearch":keywords,"gsrnamespace":0,"gsrlimit":8,
              "prop":"pageprops","ppprop":"disambiguation","format":"json","formatversion":2}
    if host.startswith("zh."):
        params["variant"] = "zh-hans"
    pages = api_json("https://"+host+"/w/api.php",params,provider).get("query",{}).get("pages",[])
    return [Record(provider,str(p["pageid"]),p["title"],f"https://{host}/?curid={p['pageid']}")
            for p in sorted(pages,key=lambda p:p.get("index",0))
            if p.get("pageid",0)>0 and "disambiguation" not in (p.get("pageprops") or {})]


def wiki_excerpt(record):
    host, _ = WIKIS[record.provider]
    if not record.identifier.isdigit():
        raise ValueError("无效的维基条目标识。")
    endpoint = "https://" + host + "/w/api.php"
    # English Wikisource does not provide TextExtracts. Other wikis may return
    # converted plain text, so use it when available.
    if record.provider == EN_WIKISOURCE:
        return wiki_rendered_excerpt(record, endpoint)
    params = {"action":"query","prop":"extracts","pageids":record.identifier,"exchars":1200,
              "explaintext":1,"exsectionformat":"plain","format":"json","formatversion":2}
    if host.startswith("zh."):
        params["variant"] = "zh-hans"
    pages = api_json(endpoint, params, record.provider).get("query", {}).get("pages", [])
    excerpt = next((p.get("extract", "").strip() for p in pages if str(p.get("pageid")) == record.identifier), "")
    return excerpt or wiki_rendered_excerpt(record, endpoint)


def wiki_rendered_excerpt(record, endpoint):
    params = {"action": "parse", "pageid": record.identifier, "prop": "text", "format": "json", "formatversion": 2}
    if urlsplit(endpoint).hostname.startswith("zh."):
        params["variant"] = "zh-hans"
    html = first_text(api_json(endpoint, params, record.provider).get("parse", {}).get("text"))
    reader = Paragraphs()
    reader.feed(html)
    reader.close()
    return "\n".join(reader.paragraphs).strip()[:1200]


def plos_records(keywords):
    tokens = re.findall(r"[\w-]+", keywords)[:5]
    if not tokens:
        return []
    phrase = " ".join(tokens)
    terms = " AND ".join(f'everything:"{token}"' for token in tokens)
    abstract_terms = " AND ".join(f'abstract:"{token}"' for token in tokens)
    params = {"q": f'title:"{phrase}"^2 OR ({abstract_terms})^3 OR ({terms})', "fq": "doc_type:full",
              "fl": "id,title_display,body,abstract", "wt": "json", "rows": 12}
    entries = api_json("https://api.plos.org/search", params, PLOS)["response"]["docs"]
    records = []
    for item in entries:
        doi = first_text(item.get("id"))
        if not re.fullmatch(r"10\.1371/journal\.[\w.]+", doi):
            continue
        title = clean(first_text(item.get("title_display"))) or doi
        body = clean(first_text(item.get("body")))
        abstract = clean(first_text(item.get("abstract")))
        if 13 <= len(body) <= 200_000 and sum(c.isalnum() for c in body) >= 13:
            # PLOS returns these as separate fields. DOI deduplication may later
            # replace an abstract-only record, so retain both when available.
            if abstract and abstract not in body and len(abstract)+len(body)+2 <= 200_000:
                body = abstract + "\n\n" + body
            records.append(Record(PLOS, doi, title, "https://doi.org/" + doi, abstract, doi, body))
        elif sum(c.isalnum() for c in abstract) >= 13:
            records.append(Record(PLOS, doi, title, "https://doi.org/" + doi, abstract, doi))
    return records


def federal_text_path(url, identifier):
    pattern = r"/documents/full_text/text/\d{4}/\d{2}/\d{2}/" + re.escape(identifier) + r"\.txt"
    path = url.removeprefix(FEDERAL_REGISTER_SITE)
    return path if url.startswith(FEDERAL_REGISTER_SITE) and re.fullmatch(pattern, path) else ""


def federal_records(keywords):
    params = {"conditions[term]": keywords, "per_page": 12,
              "fields[]": ["document_number", "title", "html_url", "raw_text_url"]}
    entries = api_json(FEDERAL_REGISTER_SITE + "/api/v1/documents.json", params, FEDERAL_REGISTER).get("results", [])
    records = []
    for item in entries:
        uid = first_text(item.get("document_number"))
        url = first_text(item.get("html_url"))
        raw_url = first_text(item.get("raw_text_url"))
        if (re.fullmatch(r"[A-Z]?\d{1,4}-\d{1,8}", uid)
                and url.startswith(FEDERAL_REGISTER_SITE + "/documents/") and federal_text_path(raw_url, uid)):
            records.append(Record(FEDERAL_REGISTER, uid, clean(first_text(item.get("title"))) or uid, url,
                                  full_text_url=raw_url))
    return records


def federal_text(record):
    path = federal_text_path(record.full_text_url, record.identifier)
    if not path:
        raise ValueError("公报没有可用的官方原文链接。")
    raw = fetch(path, FEDERAL_REGISTER_SITE, record.provider).decode("utf-8-sig", errors="replace")
    pre = re.search(r"<pre\b[^>]*>(.*?)</pre\s*>", raw, flags=re.I | re.S)
    if not pre and re.search(r"<(?:html|body)\b", raw, flags=re.I):
        raise ValueError("公报未返回可读取的原文。")
    return clean(pre[1] if pre else raw)


def china_law_records(keywords):
    params = {"searchRange": 1, "searchType": 2, "searchContent": keywords,
              "sxrq": [], "gbrq": [], "sxx": [], "gbrqYear": [], "flfgCodeId": [], "zdjgCodeId": [],
              "orderByParam": {"order": "-1", "sort": ""}, "pageNum": 1, "pageSize": 12}
    data = json.loads(fetch("/law-search/search/list", CHINA_LAW_SITE, CHINA_LAW,
                            payload=params, referer=CHINA_LAW_SITE + "/"))
    if data.get("code") != 200 or not isinstance(data.get("rows"), list):
        raise ValueError("国家法律法规数据库未返回有效的检索结果。")
    result = []
    for item in data["rows"]:
        identifier = first_text(item.get("bbbs"))
        if not re.fullmatch(r"[a-f0-9]{32}", identifier):
            continue
        title = clean(re.sub(r"</?em\b[^>]*>", "", first_text(item.get("title")), flags=re.I))
        date = first_text(item.get("gbrq"))
        if date:
            title += f"（{date} 公布）"
        link = f"{CHINA_LAW_SITE}/law-search/search/flfgDetails?bbbs={identifier}"
        result.append(Record(CHINA_LAW, identifier, title or identifier, link, full_text_url=link))
    return result


def china_law_text(record):
    if not re.fullmatch(r"[a-f0-9]{32}", record.identifier):
        raise ValueError("无效的法规文献标识。")
    endpoint = CHINA_LAW_SITE + "/law-search/download/pc"
    params = {"format": "docx", "bbbs": record.identifier, "fileId": ""}
    payload = api_json(endpoint, params, CHINA_LAW)
    location = urlsplit(first_text((payload.get("data") or {}).get("url")))
    storage = "flkoss.obs-bj2.cucloud.cn"
    if (location.scheme != "https" or location.netloc != storage or not location.query
            or not re.fullmatch(r"/prod/\d{8}/[a-f0-9]{32}\.docx", location.path)):
        raise ValueError("法规没有可用的官方 Word 原文。")
    document = fetch(location.path + "?" + location.query, f"https://{storage}", CHINA_LAW)
    try:
        with ZipFile(BytesIO(document)) as archive:
            info = archive.getinfo("word/document.xml")
            if info.file_size > 8_000_000:
                raise ValueError("法规正文过大。")
            root = ET.fromstring(archive.read(info))
    except (BadZipFile, KeyError, ET.ParseError) as error:
        raise ValueError("法规 Word 原件无法解析。") from error
    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    return "\n".join("".join(node.text or "" for node in para.iter(ns + "t"))
                     for para in root.iter(ns + "p")).strip()


FIGSHARE_API = "https://api.figshare.com/v2/articles"


def figshare_records(keywords):
    result = json.loads(fetch("/search", FIGSHARE_API, FIGSHARE,
                              payload={"search_for": keywords, "limit": 12}))
    if not isinstance(result, list):
        raise ValueError("Figshare 未返回可用的检索结果。")
    records = []
    for article in result:
        identifier = str(article.get("id") or "")
        title = clean(first_text(article.get("title")))
        if not identifier.isdigit() or not title:
            continue
        doi = first_text(article.get("doi"))
        link = "https://doi.org/" + quote(doi, safe="/") if doi else f"https://figshare.com/articles/{identifier}"
        records.append(Record(FIGSHARE, identifier, title, link, doi=doi))
    return records


def figshare_text(record):
    if not record.identifier.isdigit():
        raise ValueError("无效的 Figshare 文献标识。")
    data = api_json(f"{FIGSHARE_API}/{record.identifier}", {}, FIGSHARE)
    return clean(first_text(data.get("description")))


def gutenberg_records(keywords):
    query = urlencode({"query": keywords})
    feed = ET.fromstring(fetch("/ebooks/search.opds/?" + query, GUTENBERG_SITE, GUTENBERG))
    records = []
    for entry in feed.findall("{*}entry"):
        url = entry.findtext("{*}id") or ""
        book = re.fullmatch(r"https://www\.gutenberg\.org/ebooks/([1-9]\d{0,7})\.opds", url)
        title = clean(entry.findtext("{*}title"))
        if book and title:
            records.append(Record(GUTENBERG, book[1], title, f"{GUTENBERG_SITE}/ebooks/{book[1]}"))
    return records[:12]


def gutenberg_text(record):
    identifier = record.identifier
    if not re.fullmatch(r"[1-9]\d{0,7}", identifier):
        raise ValueError("无效的古登堡图书标识。")
    meta_path = f"/cache/epub/{identifier}/pg{identifier}.rdf"
    meta = ET.fromstring(fetch(meta_path, GUTENBERG_SITE, GUTENBERG))
    rights = meta.findtext(".//{http://purl.org/dc/terms/}rights") or ""
    if "public domain" not in rights.casefold():
        raise ValueError("这本书未标明为公版作品。")
    # The official mirror offers the plain-text editions separately from the website.
    branch = "/".join(identifier[:-1]) or "0"
    prefix = f"/{branch}/{identifier}/{identifier}"
    for suffix in (".txt", "-8.txt", "-0.txt"):
        try:
            raw = fetch(prefix + suffix, GUTENBERG_MIRROR, GUTENBERG)
        except ValueError as error:
            if getattr(error.__cause__, "code", None) == 404:
                continue
            raise
        try:
            body = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            body = raw.decode("cp1252", errors="replace")
        match = re.search(r"^\*{3}\s*START OF (?:THE|THIS) PROJECT GUTENBERG EBOOK[^\n]*\n(.*?)"
                          r"(?=^\*{3}\s*END OF|\Z)", body, flags=re.I | re.M | re.S)
        if match:
            return " ".join(match[1].split())[:120_000]
    raise ValueError("这本书未提供可读取的纯文本版。")


class Paragraphs(HTMLParser):
    def __init__(self, article_class=None):
        super().__init__(convert_charrefs=True)
        self.article_class = article_class
        self.article = article_class is None
        self.paragraph = None
        self.paragraphs = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        classes = (dict(attrs).get("class") or "").split()
        if tag == "article" and self.article_class in classes:
            self.article = True
        if self.article and tag == "p" and (self.article_class is None or "ltx_p" in classes):
            self.paragraph = []
        if tag in ("style", "script"):
            self.hidden += 1

    def handle_data(self, data):
        if self.paragraph is not None and not self.hidden:
            self.paragraph.append(data)

    def handle_endtag(self, tag):
        if tag in ("style", "script") and self.hidden:
            self.hidden -= 1
        if tag == "p" and self.paragraph is not None:
            self.paragraphs.append(" ".join("".join(self.paragraph).split()))
            self.paragraph = None
        if tag == "article" and self.article_class is not None:
            self.article = False


def arxiv_with_body(record):
    if not re.fullmatch(r"\d{4}\.\d{4,5}(?:v\d+)?", record.identifier) or record.identifier[:4] < "2312":
        return record
    try:
        data = fetch("/html/" + record.identifier, "https://arxiv.org", "arXiv")
        parser = Paragraphs("ltx_document")
        parser.feed(data.decode("utf-8", errors="replace"))
        parser.close()
        body = "\n".join(parser.paragraphs).strip()
        if 13 <= sum(char.isalnum() for char in body) and len(body) <= 200_000:
            return replace(record, full_text=body)
    except ValueError:
        pass  # arXiv does not provide HTML for every public preprint.
    return record


def search_records(provider, keywords):
    if provider in (archives.CX,archives.CAMPUS,archives.NTU):
        return archives.search(provider,keywords)
    if provider == chinese_fulltext.PROVIDER:
        return chinese_fulltext.search(keywords)
    if provider in WIKIS:
        return wiki_search(provider, keywords)
    if provider == PLOS:
        return plos_records(keywords)
    if provider == FEDERAL_REGISTER:
        return federal_records(keywords)
    if provider == CHINA_LAW:
        return china_law_records(keywords)
    if provider == FIGSHARE:
        return figshare_records(keywords)
    if provider == GUTENBERG:
        return gutenberg_records(keywords)
    if provider in CATALOGUES:
        records = []
        for uid, name, url, body, doi in catalogue_records(provider, keywords):
            text = clean(first_text(body))
            if sum(c.isalnum() for c in text) >= 13:
                records.append(Record(provider, uid, clean(first_text(name)) or uid, url, text, first_text(doi)))
        return records[:12]
    if provider == "Europe PMC":
        return [Record(provider, item["pmcid"], item.get("title") or item["pmcid"],
                       "https://europepmc.org/articles/"+item["pmcid"], doi=item.get("doi") or "")
                for item in article_results(keywords)]
    rows = []
    identifiers = {}
    lookup_doi = canonical_doi(keywords) if provider in ("Crossref", "DataCite") else ""
    if lookup_doi:
        keywords = lookup_doi
    if provider == "Crossref":
        params = {"filter": "has-abstract:true", "rows": 12, "select": "DOI,title,abstract"}
        if DOI.fullmatch(keywords):
            params["filter"] += ",doi:" + keywords
        else:
            params["query.bibliographic"] = keywords
        data = json.loads(fetch("works?" + urlencode(params), "https://api.crossref.org/", provider))
        for item in data["message"]["items"]:
            doi = item["DOI"]
            rows.append((doi, (item.get("title") or [doi])[0], "https://doi.org/"+doi, item.get("abstract")))
    elif provider == "DataCite":
        params = {"query": keywords, "page[size]": 30}
        data = json.loads(fetch("dois?" + urlencode(params), "https://api.datacite.org/", provider))
        for item in data["data"]:
            info = item["attributes"]
            doi = info["doi"]
            abstract = next((d["description"] for d in info.get("descriptions", [])
                             if d.get("descriptionType") == "Abstract"), "")
            kind = info.get("types", {}).get("resourceTypeGeneral", "")
            title = (info.get("titles") or [{}])[0].get("title", doi)
            rows.append((doi, f"{title} ({kind})" if kind else title, "https://doi.org/"+doi, abstract))
    elif provider == "arXiv":
        params = {"search_query": " AND ".join("all:"+word for word in keywords.split()),
                  "max_results": 12, "sortBy": "relevance"}
        root = ET.fromstring(fetch("query?" + urlencode(params), "https://export.arxiv.org/api/", provider))
        for entry in root.findall("{*}entry"):
            uid = (entry.findtext("{*}id") or "").split("/abs/")[-1]
            if not re.fullmatch(r"(?:[a-zA-Z.\-]+/)?[0-9.]+(?:v\d+)?", uid):
                continue
            identifiers[uid] = entry.findtext("{*}doi") or ""
            rows.append((uid, entry.findtext("{*}title"), "https://arxiv.org/abs/"+uid,
                         entry.findtext("{*}summary")))
    else:
        raise ValueError("未知的学术来源。")
    records = []
    for uid, title, url, raw in rows:
        abstract = clean(raw)
        if sum(c.isalnum() for c in abstract) >= 13:
            doi = uid if provider in ("Crossref", "DataCite") else identifiers.get(uid, "")
            if lookup_doi and canonical_doi(doi) != lookup_doi:
                continue
            records.append(Record(provider, uid, clean(title) or uid, url, abstract, doi))
    return records[:12]
