"""Per-finding author decisions, version matching and reading positions."""
from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass
from difflib import SequenceMatcher
from hashlib import sha256
import json
import re

from paper_sections import HEADING
from section_consistency import TITLE
from paper_upload import cell_label, scan_layout


STATUSES = ("待核实", "待修改", "已核实")
SENTENCE_END = re.compile(r"[。！？!?；;\n]|\.(?=\s|$)")
NUMBER = re.compile(r"\d+(?:\.\d+)?")


def digest(*parts):
    return sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()


@dataclass(frozen=True)
class Finding:
    key: str
    line: int
    section: str
    kind: str
    quote: str
    context: str
    start: int
    end: int
    evidence: str
    source: str
    exact: str
    related: str
    rule: str
    offset: int
    cell: tuple = ()
    cell_text: str = ""

    @property
    def location(self):
        if self.cell:
            return cell_label(self.cell)
        return f"第 {self.line} 段"


@dataclass(frozen=True)
class Review:
    status: str = STATUSES[0]
    note: str = ""
    origin_version: int | None = None
    previous_status: str = ""
    previous_note: str = ""
    previous_evidence: str = ""


def findings(data, report):
    rows = data["rows"]
    paper = "\n".join(row[0] for row in rows)
    boundaries = [m.end() for m in SENTENCE_END.finditer(paper)]
    sections, starts = [], []
    section, offset = "正文", 0
    for text, style, level, *_ in rows:
        section_title = TITLE.fullmatch(text.strip())
        if section_title:
            section = text if not section_title[2] else section_title[1]
        elif level or style.lower().startswith(("heading", "标题")) or (len(text) < 80 and HEADING.match(text)):
            section = text
        starts.append(offset)
        sections.append(section)
        offset += len(text) + 1
    items = []
    sentence_ids = {}

    def append(line, kind, a, b, evidence, source, origin):
        # Keep the adjacent sentence in the identity: two different claims can
        # both contain “75%”. Paragraph movement alone must not change it.
        before = bisect_right(boundaries, a) - 1
        after = bisect_left(boundaries, b)
        sentence_left = boundaries[before] if before >= 0 else 0
        sentence_right = boundaries[after] if after < len(boundaries) else len(paper)
        bounds = (sentence_left, sentence_right)
        if bounds not in sentence_ids:
            sentence = paper[sentence_left:sentence_right].strip()
            sentence_ids[bounds] = digest(sentence), digest(NUMBER.sub("#", sentence))
        sentence_id, numeric_shape = sentence_ids[bounds]
        quote = paper[a:b]
        left, right = max(sentence_left, a-100), min(sentence_right, b+100)
        exact = digest(kind, sentence_id, quote, source, evidence)
        related = digest(kind, numeric_shape, NUMBER.sub("#", quote))
        rule = digest(kind, source, NUMBER.sub("#", evidence))
        key = digest(exact, line, a-starts[line-1], origin)
        if source and report.get("run_id"):
            key = f"scan-{report['run_id']}-{key}"
        items.append(Finding(key, line, sections[line-1],
                             kind, quote, paper[left:right], a-left, b-left, evidence,
                             source, exact, related, rule, a))

    # audit emits its findings in text order, but different rules may
    # independently report the same excerpt. Track each rule's occurrences.
    positions = {}
    for line, kind, quote, reason in data["issues"]:
        signature = (line, kind, quote, reason)
        text = rows[line-1][0]
        at = text.find(quote, positions.get(signature, 0))
        if at < 0:
            continue
        positions[signature] = at + len(quote)
        a = starts[line-1] + at
        append(line, kind, a, a+len(quote), reason, "", "")

    # A scan can include table paragraphs between body lines. Translate scan
    # coordinates back to the unchanged proofreading or Word cell coordinate.
    parts = report.get("table_parts",[])
    if parts:
        scan, addresses = scan_layout(rows,parts)
        scan_starts = [a[0] for a in addresses]
    def source_item(kind,a,b,evidence,source,origin):
        if not parts:
            append(bisect_right(starts,a),kind,a,b,evidence,source,origin)
            return
        base,line,cell = addresses[bisect_right(scan_starts,a)-1]
        if not cell:
            shift = starts[line-1]-base
            append(line,kind,a+shift,b+shift,evidence,source,origin)
            return
        text = parts[line-len(rows)-1][-1]
        quote = scan[a:b]
        start,end = a-base,b-base
        left,right = max(0,start-100),min(len(text),end+100)
        exact = digest(kind,cell,text,quote,source,evidence)
        key = digest(exact,start,origin)
        if report.get("run_id"):
            key = f"scan-{report['run_id']}-{key}"
        items.append(Finding(key,line,f"表 {cell[0]}",kind,quote,text[left:right],
                             start-left,end-left,evidence,source,exact,digest(kind,cell,quote),
                             digest(kind,cell,source,evidence),start,cell,text))

    sources = dict(report.get("sources", []))
    fresh = report.get("fresh") or {}
    common = fresh.get("common",[])
    common_starts = [item["start"] for item in common]
    for source, a, b, c, d in fresh.get("items", []):
        position = bisect_right(common_starts,a)-1
        if position>=0 and b<=common[position]["stop"]:
            continue  # These matches remain accessible in the source report.
        source_item("文字重合", a, b, sources[source][c:d], source, (c, d))
    for pair in report.get("semantic", []):
        a = pair["start"]
        context=pair.get("direction","")
        if "reference_start" in pair:
            context+=f" · 来源第 {pair['reference_start']+1} 字"
        source_item(pair["label"], a, a+len(pair["original"]),
                    pair["reference"]+"\n"+(context+"\n" if context else "")+pair["reason"], pair["source"], "semantic")
    return sorted(items, key=lambda f: (f.line, f.start, f.kind, f.source, f.key))


def init_review(db):
    db.execute("""CREATE TABLE IF NOT EXISTS author_reviews(
        version INTEGER NOT NULL REFERENCES versions(id) ON DELETE CASCADE,
        item TEXT NOT NULL, line INTEGER NOT NULL, kind TEXT NOT NULL, quote TEXT NOT NULL,
        evidence TEXT NOT NULL, source TEXT NOT NULL, status TEXT NOT NULL, note TEXT NOT NULL,
        origin_version INTEGER REFERENCES versions(id) ON DELETE SET NULL,
        previous_status TEXT NOT NULL, previous_note TEXT NOT NULL, previous_evidence TEXT NOT NULL,
        PRIMARY KEY(version, item))""")
    db.execute("""CREATE TABLE IF NOT EXISTS reading_positions(
        version INTEGER PRIMARY KEY REFERENCES versions(id) ON DELETE CASCADE,
        item TEXT NOT NULL, sequence INTEGER NOT NULL)""")


def _stored(db, vid):
    return {row["item"]: Review(row["status"], row["note"], row["origin_version"],
                                 row["previous_status"], row["previous_note"], row["previous_evidence"])
            for row in db.execute("SELECT * FROM author_reviews WHERE version=?", (vid,))}


def _insert(db, vid, item, review):
    db.execute("""INSERT INTO author_reviews
        (version,item,line,kind,quote,evidence,source,status,note,origin_version,
         previous_status,previous_note,previous_evidence)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(version,item) DO NOTHING""",
        (vid, item.key, item.line, item.kind, item.quote, item.evidence, item.source,
         review.status, review.note, review.origin_version, review.previous_status,
         review.previous_note, review.previous_evidence))


def save_review(db, vid, item, status, note):
    if status not in STATUSES:
        raise ValueError("请选择有效的复核状态。")
    _insert(db, vid, item, Review(status, note))
    db.execute("UPDATE author_reviews SET status=?,note=? WHERE version=? AND item=?",
               (status, note, vid, item.key))


def _unique_pairs(current, previous, attribute):
    currents, priors = defaultdict(list), defaultdict(list)
    for item in current:
        currents[getattr(item, attribute)].append(item)
    for item in previous:
        priors[getattr(item, attribute)].append(item)
    for signature, group in currents.items():
        candidates = priors.get(signature, [])
        if len(group) == len(candidates) == 1:
            yield group[0], candidates[0]


def sync_reviews(db, vid, items, old_id=None, old_items=()):
    current_states = _stored(db, vid)
    old_states = _stored(db, old_id) if old_id is not None else {}
    if old_states:
        paired_new, paired_old = set(), set()
        def inherit(item, prior, unchanged):
            state = old_states.get(prior.key)
            if state is None or item.key in current_states:
                return
            if unchanged:
                review = Review(state.status, state.note, old_id)
            else:
                evidence = f"{prior.source}\n{prior.evidence}" if prior.source else prior.evidence
                review = Review(STATUSES[0], "", old_id, state.status, state.note, evidence)
            _insert(db, vid, item, review)
        # Count all findings, including unreviewed twins, for uniqueness.
        for item, prior in _unique_pairs(items, old_items, "exact"):
            paired_new.add(item.key)
            paired_old.add(prior.key)
            inherit(item, prior, True)
        def remaining(attribute):
            return _unique_pairs((item for item in items if item.key not in paired_new),
                                 (item for item in old_items if item.key not in paired_old),
                                 attribute)
        for item, prior in remaining("related"):
            paired_new.add(item.key)
            paired_old.add(prior.key)
            inherit(item, prior, False)
        # An edited passage can still have the same distinctive rule evidence.
        # Borrow only the prior note on a unique, closely related passage.
        for item, prior in remaining("rule"):
            if prior.key in old_states:
                current = NUMBER.sub("#", item.context[:800])
                former = NUMBER.sub("#", prior.context[:800])
                similarity = SequenceMatcher(None, current, former, autojunk=False).ratio()
                if similarity >= .82:
                    inherit(item, prior, False)
        current_states = _stored(db, vid)
    return {item.key: current_states.get(item.key, Review()) for item in items}


def history(db, vid, items):
    active = {item.key for item in items}
    return [dict(row) for row in db.execute(
        "SELECT * FROM author_reviews WHERE version=? ORDER BY line,item", (vid,))
        if row["item"] not in active]


def remember_position(db, vid, key):
    # A monotone sequence avoids timestamp ties and remains atomic across tabs.
    db.execute("""INSERT INTO reading_positions(version,item,sequence)
        SELECT ?,?,coalesce(max(sequence),0)+1 FROM reading_positions WHERE true
        ON CONFLICT(version) DO UPDATE SET item=excluded.item,sequence=excluded.sequence
        WHERE item!=excluded.item OR sequence!=excluded.sequence-1""", (vid, key))


def last_position(db, project=None, version=None):
    row = db.execute("""SELECT v.project, r.version, r.item FROM reading_positions r
        JOIN versions v ON v.id=r.version
        WHERE (? IS NULL OR v.project=?) AND (? IS NULL OR r.version=?)
        ORDER BY r.sequence DESC LIMIT 1""", (project, project, version, version)).fetchone()
    return tuple(row) if row else None
