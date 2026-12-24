from collections import Counter
from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor, as_completed
import re
from xml.etree import ElementTree as ET

from academic_db import (
    BANK, CHINA_LAW, DATAVERSE, DRYAD, ENCYCLOPEDIA, EN_WIKISOURCE, FEDERAL_REGISTER, FIGSHARE, GUTENBERG, INSPIRE,
    LIBRARY, NASA, OPENAIRE, OPENREVIEW, OSTI, PKU_DATA, PLOS, PROVIDERS, PUBMED, TECHNICAL_REPOSITORIES,
    TEXTBOOKS, THESIS_REPOSITORIES, USGS, WIKIS, ZENODO, article_body, arxiv_with_body, china_law_text,
    federal_text, figshare_text, gutenberg_text, search_records, wiki_excerpt,
)
from source_scope import Materials, candidate_groups, validate_material
from source_identity import canonical_doi, keys_for
from chinese_journals import PROVIDER as CHINESE_JOURNALS
import chinese_fulltext
import research_archives as archives
from plagiarism_skill import DOI, extra_queries
from paper_sections import chapter_queries, ranked, shingles


def listed_terms(text, marker):
    explicit = re.search(r"(?im)^[ \t]*(?:"+marker+r")[ \t]*[:：][ \t]*([^\r\n]{2,150})",text)
    if not explicit:
        return ""
    words = re.findall(r"[\w-]+", explicit[1], re.UNICODE)
    return " ".join(dict.fromkeys(w[:36] for w in words[:12]))[:100].strip()


def query_terms(text):
    explicit = listed_terms(text,r"关键[词字]|key\s*words?")
    if explicit:
        return explicit
    sample = text[:12000]
    words = re.findall(r"[A-Za-z][A-Za-z0-9-]{2,}|[\u3400-\u9fff]{2,}", sample.lower())
    ignore = set(("the and for with from this that study abstract results were these paper using are was have "
                  "our also suggest such those many which not about how will both each their more than can has "
                  "been other into between used 摘要 研究 结果 论文 方法 本文").split())
    tokens = []
    for word in words:
        if word in ignore:
            continue
        if len(word)>6 and '\u3400' <= word[0] <= '\u9fff':
            # Avoid five overlapping trigrams from the start of a sentence.
            # Keep intact phrases around common Chinese clause boundaries.
            parts=re.split(r"^(?:本文|本研究|研究|基于|通过|在|为)|分别|以及|采用|构建|分析|基于|通过|[和与的是及对]",word)
            tokens.extend(part[:10] for part in parts if len(part)>=2 and part not in ignore)
        else:
            tokens.append(word)
    counts = Counter(tokens)
    # A short English excerpt usually contains few repeated terms. Prefer
    # informative long words on ties, without displacing Chinese topic words.
    english = not re.search(r"[\u3400-\u9fff]", sample)
    terms = sorted(counts,key=lambda t:(-counts[t], -min(len(t),16) if english else 0))
    return " ".join(term[:36] for term in terms[:5])[:100].strip()


# Field selection limits candidate retrieval; the paper still supplies its topic.
GENERAL = "综合 / 跨学科"
BROAD = ("Crossref", "DataCite", CHINESE_JOURNALS, archives.CX, archives.CAMPUS, archives.NTU,
         "OpenAlex", "DOAJ", "HAL", OPENAIRE, ZENODO, FIGSHARE, *THESIS_REPOSITORIES)
CHINESE_KEYWORD_SOURCES = {CHINESE_JOURNALS, LIBRARY, ENCYCLOPEDIA, TEXTBOOKS, PKU_DATA, CHINA_LAW,
                           archives.CX,archives.CAMPUS,archives.NTU}
ENGLISH_KEYWORD_SOURCES = {
    "ERIC", BANK, DATAVERSE, "HAL", "arXiv", "Europe PMC", PLOS, FEDERAL_REGISTER,
    PUBMED, DRYAD, INSPIRE, OPENREVIEW, EN_WIKISOURCE, GUTENBERG, *THESIS_REPOSITORIES, *TECHNICAL_REPOSITORIES,
}
FIELDS = {
    GENERAL: (PROVIDERS, ""),
    "教育学": ((*BROAD,"ERIC",PLOS,BANK,DATAVERSE,PKU_DATA,LIBRARY,ENCYCLOPEDIA,TEXTBOOKS), "education"),
    "经济与管理": ((*BROAD,"arXiv",PLOS,BANK,DATAVERSE,PKU_DATA,CHINA_LAW,FEDERAL_REGISTER,LIBRARY,ENCYCLOPEDIA), "economics"),
    "人文与社会科学": ((*BROAD,PLOS,BANK,DATAVERSE,PKU_DATA,CHINA_LAW,FEDERAL_REGISTER,GUTENBERG,
                    LIBRARY,EN_WIKISOURCE,ENCYCLOPEDIA), "social sciences"),
    "法学": ((*BROAD,BANK,CHINA_LAW,FEDERAL_REGISTER,PKU_DATA,LIBRARY,EN_WIKISOURCE,ENCYCLOPEDIA), "law"),
    "计算机与信息工程": ((*BROAD,"arXiv",OPENREVIEW,PLOS,NASA,OSTI,ENCYCLOPEDIA,TEXTBOOKS), "computer science"),
    "数学与物理": ((*BROAD,"arXiv",INSPIRE,NASA,OSTI,ENCYCLOPEDIA,TEXTBOOKS), "mathematics physics"),
    "工程技术": ((*BROAD,"arXiv",PLOS,*TECHNICAL_REPOSITORIES,ENCYCLOPEDIA,TEXTBOOKS), "engineering"),
    "生态与环境": ((*BROAD,"Europe PMC",PLOS,BANK,DATAVERSE,PKU_DATA,DRYAD,CHINA_LAW,FEDERAL_REGISTER,
                USGS,NASA,OSTI,ENCYCLOPEDIA), "environment"),
    "医学与生命科学": ((*BROAD,"Europe PMC",PUBMED,PLOS,DRYAD,ENCYCLOPEDIA), "biomedical"),
}


def material_text(record):
    if record.provider in WIKIS:
        return wiki_excerpt(record)
    if record.provider == FEDERAL_REGISTER:
        return federal_text(record)
    if record.provider == CHINA_LAW:
        return china_law_text(record)
    if record.provider == FIGSHARE:
        return record.abstract or figshare_text(record)
    if record.provider == GUTENBERG:
        return gutenberg_text(record)
    if record.provider == "Europe PMC":
        return record.abstract or article_body(record.identifier)
    return record.full_text or record.abstract


def read_material(record):
    if record.provider == "arXiv":
        record = arxiv_with_body(record)
    return record, material_text(record)


def read_group(records, notes):
    for candidate in records:
        try:
            record, text = read_material(candidate)
            validate_material(text or "")
        except (ValueError, OSError, KeyError, ET.ParseError):
            notes.append(f"{candidate.provider} · {candidate.title}：未取得可比对文本。")
        else:
            if len(records) > 1:
                providers = "、".join(dict.fromkeys(r.provider for r in records))
                notes.append(f"{record.title} · {providers} 共 {len(records)} 条同源记录，采用 {record.provider} {record.kind}。")
                # Keep all identifiers when a provider bridges two catalogues.
                alternate = set().union(*(keys_for(r) for r in records)) - keys_for(record)
                if alternate:
                    record = replace(record, aliases=tuple(sorted(set(record.aliases) | alternate)))
            return record, text
    raise ValueError("未取得可比对文本")


def supplement(materials, paper, *, chapters=False):
    """Search bounded bibliographic and sentence hints through existing APIs only."""
    queries = list(extra_queries(paper))
    if chapters:
        queries.extend(("OpenAlex", q) for q in chapter_queries(paper))
    queries = list(dict.fromkeys(queries))
    grams = shingles(paper)
    if not queries:
        materials.notes.append("补充检索：未提取到可用的参考条目或句子关键词。")
    # Independent providers run concurrently. Keep each provider serial and merge in
    # query order, so which source wins a duplicate is deterministic.
    def collect(db):
        for provider,query in queries:
            if provider!=db:
                continue
            try:
                records=search_records(db,query)
                if db == "Crossref" and DOI.fullmatch(query):
                    records=[r for r in records if canonical_doi(r.doi or r.identifier)==canonical_doi(query)]
                yield query,len(records),candidate_groups(ranked(records,grams))[:2]
            except (ValueError,OSError,KeyError,ET.ParseError):
                yield query,None,[]
                break

    providers=list(dict.fromkeys(db for db,_ in queries))
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs={db:pool.submit(list,collect(db)) for db in providers}
        for db,job in jobs.items():
            for query,count,records in job.result():
                label=f"补充检索 · {db} · {query}"
                if count is None:
                    materials.notes.append(f"{label} · 检索失败，暂停该库的补充请求。")
                    continue
                materials.notes.append(f"{label} · 返回 {count} 条候选，选读 {len(records)} 条。")
                for group in records:
                    try:
                        materials.add_record(*read_group(group, materials.notes))
                    except ValueError:
                        continue


QUICK_LIMIT, DEEP_LIMIT = 4, 8


def discover_scope(paper, field=GENERAL, *, extended=False, deep=False, local_only=False,
                   local_semantics=False, cross=True, include_tail=False, materials=None, semantic_cache=None,
                   progress=None):
    field = " ".join(field.split())[:80] or GENERAL
    providers, hint = FIELDS.get(field, (PROVIDERS, field))
    if local_only:
        providers=(CHINESE_JOURNALS,)
    query = query_terms(paper)
    primary_term = query.split()[0] if query else ""
    chinese = listed_terms(paper,r"关键[词字]")
    english = listed_terms(paper,r"key\s*words?")
    if field not in FIELDS and query:
        query = field + ' ' + query
    if not query and hint:
        query = hint
    if materials is None:
        materials = Materials()
    supplied=len(materials)
    # Search the complete paper locally, independent of the online field and keyword budget.
    providers = tuple(p for p in providers if p != chinese_fulltext.PROVIDER)
    known_fulltexts = set()
    try:
        candidates,note = chinese_fulltext.candidates(paper,deep=deep,topic=chinese)
        materials.notes.append(note)
        for candidate in candidates:
            try:
                materials.add_record(candidate,material_text(candidate))
                if candidate.full_text:
                    known_fulltexts.add(candidate.url)
            except ValueError as error:
                materials.notes.append(f"{candidate.provider} · {candidate.title}：读取失败，{error}。")
    except (OSError,ValueError):
        materials.notes.append("中文全文索引不可用，其他来源仍可比对。")
    if not query and not (extended or deep or local_semantics):
        materials.notes.append("未提取到主题词，已跳过关键词检索。")
    grams = shingles(paper)
    materials.notes.extend([f"论文学科 / 类型：{field}", f"检索词：{query}"])

    def collect(provider):
        topic = query
        if provider in CHINESE_KEYWORD_SOURCES:
            topic = chinese or query
        elif english and provider in ENGLISH_KEYWORD_SOURCES:
            topic = english
        records = search_records(provider, topic)
        used = [topic]
        if not records:
            first_term = primary_term if topic == query and primary_term else topic.split()[0]
            fallback = first_term
            if fallback != topic:
                records = search_records(provider, fallback)
                used.append(fallback)
        limit = DEEP_LIMIT if deep else QUICK_LIMIT
        unique = candidate_groups(ranked(records,grams))
        chosen = unique[:limit]
        items, notes = [], [f"{provider} · 返回 {len(records)} 条候选，去重后 {len(unique)} 条，按相关性选读 {len(chosen)} 条 · 查询：{'、'.join(used)}"]
        for group in chosen:
            try:
                items.append(read_group(group, notes))
            except ValueError:
                continue
        return items, notes

    with ThreadPoolExecutor(max_workers=12) as pool:
        jobs = {pool.submit(collect, db): db for db in providers if query}
        if local_semantics:
            try:
                from fulltext_windows import semantic_fulltexts
                extra, note = semantic_fulltexts(paper,include_tail,cache=semantic_cache,exclude=known_fulltexts)
                materials.notes.append(note)
                for record in extra:
                    try:
                        materials.add_record(record,record.full_text)
                    except ValueError as error:
                        materials.notes.append(f"中文全文片段检索 · {record.title} 读取失败，{error}。")
            except Exception:
                materials.notes.append("中文全文片段索引或本地模型不可用，保留原有逐字和关键词检索。可运行 python fulltext_windows.py 重建索引。")
            try:
                from journal_vectors import semantic_sources
                semantic=semantic_sources(paper,cross,include_tail,cache=semantic_cache)
                for record in semantic:
                    materials.add_record(record,record.abstract)
                materials.notes.append(f"中文期刊本地语义检索 · 按章节和语言选入 {len(semantic)} 条摘要，最多 24 条，后续按 DOI 合并。")
            except Exception:
                materials.notes.append("中文期刊语义索引不可用或需要重建，保留关键词检索结果。")
        if progress:
            # Announce actual completion, but merge in provider order so a slow
            # network cannot change deduplication, ordering or evidence labels.
            for n,job in enumerate(as_completed(jobs),1):
                progress(n,len(jobs))
        for job, db in jobs.items():
            try:
                items, notes = job.result()
                materials.notes.extend(notes)
                for rec,text in items:
                    try:
                        materials.add_record(rec, text)
                    except ValueError as error:
                        materials.notes.append(f"{db} · {rec.title}：{error}。")
            except (ValueError, OSError, KeyError, ET.ParseError):
                materials.notes.append(f"{db}：检索失败")
    if (extended or deep) and not local_only:
        supplement(materials, paper, chapters=deep)
    if supplied and len(materials)==supplied:
        materials.notes.append("未找到自动候选，仅比对已读取的指定资料。")
    return materials.unpack()


def discover(paper, field=GENERAL):
    return discover_scope(paper, field)[:3]
