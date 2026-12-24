"""Local manuscript versions and review evidence."""
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime
from difflib import SequenceMatcher
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3

from discovery import discover_scope
from source_scope import saved_scope
from paper_match import compare_passages
from match_guidance import common_literals, review_points
from plagiarism_skill import citation_matches
from proofreading import audit, RATIO, COUNT_RATE, SURVEY
from section_consistency import cross_section_issues
from research_checks import RULES as RESEARCH_RULES, evaluate
from numeric_check import check_pass_rates
from format_profiles import CustomStandard, GENERAL, PROFILES, check_template
from paper_sections import sections, body_stats


def database_path():
    return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "TruthLens" / "projects.sqlite3"


@contextmanager
def database(path=None):
    path = Path(path) if path is not None else database_path()
    path.parent.mkdir(parents=True,exist_ok=True)
    db = sqlite3.connect(path,timeout=20)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys=ON")
        db.executescript("""
        CREATE TABLE IF NOT EXISTS personal_sources(id INTEGER PRIMARY KEY AUTOINCREMENT,title TEXT NOT NULL,
          body TEXT NOT NULL,url TEXT NOT NULL,digest TEXT UNIQUE NOT NULL,created TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS personal_records(source INTEGER PRIMARY KEY REFERENCES personal_sources ON DELETE CASCADE,
          provider TEXT NOT NULL,identifier TEXT NOT NULL,doi TEXT NOT NULL,kind TEXT NOT NULL,original_title TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS match_reports(id INTEGER PRIMARY KEY AUTOINCREMENT,title TEXT NOT NULL,
          created TEXT NOT NULL,scope TEXT NOT NULL,summary TEXT NOT NULL,html TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS projects(id INTEGER PRIMARY KEY, name TEXT NOT NULL, field TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS versions(id INTEGER PRIMARY KEY, project INTEGER REFERENCES projects ON DELETE CASCADE,
          num INTEGER, digest TEXT, created TEXT, payload TEXT, UNIQUE(project,num), UNIQUE(project,digest));
        CREATE TABLE IF NOT EXISTS word_originals(
          version INTEGER PRIMARY KEY REFERENCES versions ON DELETE CASCADE, body BLOB NOT NULL);
        CREATE TABLE IF NOT EXISTS paragraph_edits(
          version INTEGER REFERENCES versions ON DELETE CASCADE, line INTEGER NOT NULL,
          body TEXT NOT NULL, PRIMARY KEY(version,line));
        CREATE TABLE IF NOT EXISTS scans(version INTEGER REFERENCES versions ON DELETE CASCADE, id INTEGER PRIMARY KEY, result TEXT);
        CREATE INDEX IF NOT EXISTS scans_by_version ON scans(version,id);
        CREATE TABLE IF NOT EXISTS scan_meta(
          scan INTEGER PRIMARY KEY REFERENCES scans(id) ON DELETE CASCADE,
          mode TEXT NOT NULL, state TEXT NOT NULL, created TEXT NOT NULL, token TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS decisions(version INTEGER REFERENCES versions ON DELETE CASCADE, item TEXT, note TEXT,
          PRIMARY KEY(version,item));
        CREATE TABLE IF NOT EXISTS custom_standards(id INTEGER PRIMARY KEY, name TEXT NOT NULL COLLATE NOCASE UNIQUE,
          rules TEXT NOT NULL);
        """)
        with db:
            yield db
    finally:
        db.close()


def custom_standards(db):
    return {
        f"custom-{row['id']}": CustomStandard(name=row["name"], **json.loads(row["rules"]))
        for row in db.execute("SELECT id, name, rules FROM custom_standards ORDER BY id")
    }


def save_custom_standard(db, standard):
    rules = asdict(standard)
    name = rules.pop("name")
    try:
        cursor = db.execute("INSERT INTO custom_standards(name, rules) VALUES (?, ?)",
                            (name, json.dumps(rules, ensure_ascii=False)))
    except sqlite3.IntegrityError as exc:
        raise ValueError("这个标准名称已经存在，请换一个名称。") from exc
    return f"custom-{cursor.lastrowid}"


def read_version(payload):
    data = json.loads(payload)
    data.setdefault("tables", [])
    if data.get("rules", 1) == 1:
        data["issues"].extend(list(issue) for issue in cross_section_issues(data["rows"]))
        data["issues"].sort(key=lambda issue: issue[0])
        data["rules"] = 2
    if "format_indices" not in data:
        # Classify the findings the author actually received in this saved draft.
        format_findings = set()
        audit(data["rows"], data["tables"], format_findings=format_findings)
        data["format_indices"] = [i for i, issue in enumerate(data["issues"]) if tuple(issue) in format_findings]
    data.setdefault("profile", GENERAL)
    data.setdefault("format_notes", [])
    data.setdefault("content", True)
    data.setdefault("formatting", True)
    return data


def version_profile(data):
    profile = data["profile"]
    return CustomStandard(**profile) if isinstance(profile,dict) else profile


CONTENT_RULES = ("比例与通过率", "数据一致性", *RESEARCH_RULES, "AI 跨章节审查")
FORMAT_RULES = ("标题层级", "图表编号", "引用编号", "Word 标题版式")


def save(db, project, name, field, rows, tables, raw, filetype, profile=GENERAL, *,
         content=True, formatting=True, source=b"", revision_of=None, read_notes=()):
    if not formatting:
        profile = GENERAL
    if not isinstance(profile, CustomStandard) and profile not in PROFILES:
        raise ValueError("请选择已有的格式标准。")
    formats, measured, coverage = set(), set(), {}
    issues, notes = [], []
    if content or formatting:
        issues = audit(rows,tables,format_findings=formats,coverage=coverage)
        issues = [item for item in issues if (formatting if item in formats else content)]
    research=None
    if content:
        extra,research=evaluate(rows,tables,raw,filetype,source)
        issues.extend(extra)
        coverage.update(research["counts"])
    if formatting:
        template, notes = check_template(profile,rows,raw,filetype,measured_items=measured)
        formats.update(template)
        issues.extend(template)
    issues.sort(key=lambda issue: issue[0])
    rules = (CONTENT_RULES[:-1] if content else ()) + (FORMAT_RULES if formatting else ())
    checked = [name for name in rules if name in coverage] + sorted(measured)
    skipped = [name for name in rules if name not in coverage]
    format_indices = [i for i, issue in enumerate(issues) if issue in formats]
    snapshot = asdict(profile) if isinstance(profile,CustomStandard) else profile
    payload=json.dumps(dict(rows=rows,tables=tables,issues=issues,rules=4,filetype=filetype,research=research,
                            revision_of=revision_of, source_digest=sha256(source).hexdigest() if source else "",
                            content=content,formatting=formatting,checked=checked,skipped=skipped,
                            format_indices=format_indices,profile=snapshot,format_notes=notes,read_notes=read_notes),ensure_ascii=False)
    # Keep IDs and review notes on existing drafts when using the original settings.
    tag = snapshot if isinstance(snapshot,str) else json.dumps(snapshot,sort_keys=True)
    prefix = filetype if profile == GENERAL else filetype + "\0" + tag
    if read_notes:
        # The same scan can yield more text after a language pack is installed.
        prefix += "\0extraction=" + sha256(json.dumps([rows,read_notes]).encode()).hexdigest()
    if not (content and formatting):
        prefix += f"\0content={content},formatting={formatting}"
    if content:
        prefix += "\0research-v1" + (sha256(source).hexdigest() if source else "")
    if revision_of is not None:
        prefix += f"\0revision_of={revision_of}"
    digest=sha256(prefix.encode()+b"\0"+raw).hexdigest()
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    if project is None:
        project=db.execute("INSERT INTO projects(name,field) VALUES (?,?)",(name,field)).lastrowid
    existing=db.execute("SELECT id FROM versions WHERE project=? AND digest=?",(project,digest)).fetchone()
    if existing and filetype=="docx":
        old=json.loads(db.execute("SELECT payload FROM versions WHERE id=?",existing).fetchone()[0])
        if [r[0] for r in old["rows"]]!=[r[0] for r in rows] or old.get("tables",[])!=tables:
            # A reimport can now reveal content hidden by the old control reader.
            digest=sha256(("word-controls-v2\0"+digest).encode()).hexdigest()
            existing=db.execute("SELECT id FROM versions WHERE project=? AND digest=?",(project,digest)).fetchone()
    if existing:
        if filetype == "docx":
            db.execute("INSERT OR IGNORE INTO word_originals VALUES(?,?)",(existing[0],raw))
        return project,existing[0],False
    num=db.execute("SELECT coalesce(max(num),0)+1 FROM versions WHERE project=?",(project,)).fetchone()[0]
    version=db.execute("INSERT INTO versions(project,num,digest,created,payload) VALUES (?,?,?,?,?)",
        (project,num,digest,datetime.now().isoformat(timespec="microseconds"),payload)).lastrowid
    if filetype == "docx":
        db.execute("INSERT INTO word_originals VALUES(?,?)",(version,raw))
    return project,version,True


def overlap(paper,sources,cells=()):
    if not sources:
        return None
    (hits,total,found), mask, per_source = compare_passages(paper,sources,detailed=True)
    ranking = [dict(label=name,hits=n,count=count) for (name,count,_),n in zip(found,per_source) if n]
    ranking.sort(key=lambda item:-item["hits"])
    chapters = []
    for title,start,stop in sections(paper):
        size = sum(c.isalnum() for c in paper[start:stop])
        if size:
            chapters.append(dict(title=title, start=start, hits=sum(mask[start:stop]), total=size))
    common = []
    if hits:
        _,citations = citation_matches(paper,mask)
        common = common_literals(review_points(paper,found,mask,cells,citations),paper,sources)
    return dict(hits=hits,total=total,ranking=ranking,common=common,body=body_stats(paper,sources,mask),chapters=chapters,items=[(name,m.start,m.stop,m.source_start,m.source_stop)
                for name,count,samples in found for m in samples])


def scan(version, paper, field, previous_sources, path=None, *, previous_scope=None,
         expected_version=None):
    with database(path) as db:
        row = db.execute("SELECT project,digest,created FROM versions WHERE id=?", (version,)).fetchone()
        if not row or (expected_version is not None and tuple(row) != expected_version):
            return {}
        identity = tuple(row)
        saved=latest(db,version)
    previous_sources=saved.get("baseline_sources",previous_sources)
    baseline_coverage=saved.get("baseline_coverage",previous_scope)
    baseline=overlap(paper,previous_sources)
    try:
        sources,links,notes,coverage=discover_scope(paper,field)
    except (ValueError,OSError) as exc:
        sources,links,notes,coverage=[],{},[str(exc)],[]
    cached=bool(not sources and saved.get("sources"))
    if cached:
        sources,links=saved["sources"],saved["links"]
        coverage=saved_scope(sources,links,saved.get("coverage"))
    result=dict(sources=sources,links=links,notes=notes,fresh=overlap(paper,sources),
                coverage=coverage,cached=cached,baseline=baseline,baseline_sources=previous_sources,
                baseline_coverage=saved_scope(previous_sources,coverage=baseline_coverage))
    if cached:
        result["saved_notes"]=saved.get("saved_notes",saved.get("notes",[]))
    with database(path) as db:
        db.execute("""INSERT INTO scans(version,result)
            SELECT id,? FROM versions WHERE id=? AND project=? AND digest=? AND created=?""",
            (json.dumps(result,ensure_ascii=False), version, *identity))
    return result


def scan_history(db,version):
    return db.execute("""SELECT s.id,m.mode,m.state,m.created FROM scans s
        LEFT JOIN scan_meta m ON s.id=m.scan WHERE s.version=? ORDER BY s.id DESC""",
        (version,)).fetchall()


def read_scan(db,version,run_id):
    row=db.execute("""SELECT s.result,m.mode,m.state,m.created FROM scans s
        LEFT JOIN scan_meta m ON s.id=m.scan WHERE s.version=? AND s.id=?""",
        (version,run_id)).fetchone()
    if row is None:
        return {}
    result = json.loads(row["result"])
    if row["mode"]:
        result.update(run_id=int(run_id), mode=row["mode"], state=row["state"], created=row["created"])
    return result


def latest(db,version):
    row=db.execute("SELECT id FROM scans WHERE version=? ORDER BY id DESC LIMIT 1",(version,)).fetchone()
    return read_scan(db,version,row[0]) if row else {}


def changes(old,new):
    """Pair issues conservatively. Only verifiable arithmetic earns a fixed status."""
    pending=set(range(len(new["issues"])))
    result=[]
    def shape(text):
        return re.sub(r"\d+(?:\.\d+)?","＃",text)
    for line,kind,quote,reason in old["issues"]:
        prior=old["rows"][line-1][0]
        matches=[j for j in pending if tuple(new["issues"][j][1:3])==(kind,quote)]
        if len(matches)>1:
            nearby=[j for j in matches if new["issues"][j][0]==line and new["issues"][j][3]==reason]
            matches=nearby[:1] or [j for j in matches if new["rows"][new["issues"][j][0]-1][0]==prior]
        if len(matches)==1:
            j=matches[0]
            pending.remove(j)
            result.append(("仍存在",prior,new["rows"][new["issues"][j][0]-1][0],new["issues"][j][3]))
            continue
        candidates=[r[0] for r in new["rows"] if shape(r[0])==shape(prior)]
        arithmetic_pattern=next((pattern for pattern in (RATIO,COUNT_RATE,SURVEY) if pattern.fullmatch(quote)),None)
        if arithmetic_pattern:
            operands=arithmetic_pattern.fullmatch(quote).groups()[:2]
            candidates=[r[0] for r in new["rows"] if any(m.groups()[:2]==operands
                        for m in arithmetic_pattern.finditer(r[0]))]
        if len(candidates)==1:
            current=candidates[0]
            fixed=False
            if arithmetic_pattern:
                comparable_rates=[m[0] for m in arithmetic_pattern.finditer(current) if m.groups()[:2]==operands]
                fixed=all(not audit([(value,"",None,(),None)],[]) for value in comparable_rates)
            elif check_pass_rates(quote):
                # A different, correct rate in the same paragraph is not evidence of a fix.
                def claim(text):
                    return re.sub(r"\d+(?:\.\d+)?\s*[%％]$","%",text)
                rates=[c for c in check_pass_rates(current) if claim(c.quote)==claim(quote)]
                fixed=bool(rates) and all(c.status=="match" for c in rates)
            result.append(("已修正" if fixed else "待确认",prior,current,reason))
        else:
            words=set(prior)
            related=next((r[0] for r in new["rows"] if len(words.intersection(r[0]))>=len(words)*.5
                          and SequenceMatcher(None,prior[:512],r[0][:512]).ratio()>=.52),"")
            result.append(("待确认" if related or candidates else "未定位到原段落",prior,related,reason))
    for j in sorted(pending):
        line,kind,quote,reason=new["issues"][j]
        result.append(("新发现","",new["rows"][line-1][0],reason))
    return result
