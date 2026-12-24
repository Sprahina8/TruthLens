"""Persistent, version-bound paragraph drafts and explicit rechecks."""
from collections import Counter
from decimal import Decimal, ROUND_HALF_UP
from hashlib import sha256
from author_review import Review
from project_store import read_version, save, version_profile
from proofreading import extract_doc, read_manuscript, RATIO, COUNT_RATE, SURVEY
from word_revision import INVALID, word_copy


def original(db, vid):
    row = db.execute("SELECT body FROM word_originals WHERE version=?", (vid,)).fetchone()
    return row[0] if row else None


def edits_for(db, vid):
    return dict(db.execute("SELECT line,body FROM paragraph_edits WHERE version=? ORDER BY line",(vid,)))


def _lock_latest(db, key):
    _, vid, identity = key
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    parent = db.execute("""SELECT v.*,p.name,p.field FROM versions v JOIN projects p ON p.id=v.project
        WHERE v.project=? ORDER BY num DESC LIMIT 1""",(identity[0],)).fetchone()
    if not parent or parent["id"]!=vid or (parent["project"],parent["digest"],parent["created"])!=identity:
        raise ValueError("该稿已删除或已有新版本，请回到工作台打开最新稿。")
    return parent, read_version(parent["payload"])


def save_edit(db, key, line, text, expected):
    parent, data = _lock_latest(db,key)
    vid = parent["id"]
    rows = data["rows"]
    if not 1 <= line <= len(rows):
        raise ValueError("段落不存在，请重新选择。")
    pending = edits_for(db,vid)
    before = rows[line-1][0]
    if pending.get(line,before)!=expected:
        raise ValueError("本段已在其他页面修改。请复制当前文字，刷新后核对。")
    text = text.strip()
    if not text or len(text.splitlines())!=1 or INVALID.search(text):
        raise ValueError("请保留一个非空段落。增删或拆分段落请上传修改稿。")
    pending[line] = text
    if sum(len(pending.get(i,r[0])) for i,r in enumerate(rows,1))>200_000:
        raise ValueError("正文总长不能超过 20 万字符。")
    if text == before:
        db.execute("DELETE FROM paragraph_edits WHERE version=? AND line=?",(vid,line))
    else:
        db.execute("INSERT OR REPLACE INTO paragraph_edits VALUES(?,?,?)",(vid,line,text))


def edited_text(data, edits):
    return "\n".join(edits.get(i,r[0]) for i,r in enumerate(data["rows"],1))


def rate_edit(rows, item, current):
    """Offer a local arithmetic replacement only at the original, unambiguous span."""
    if item.kind!="确定错误" or item.source:
        return
    start = item.offset - sum(len(row[0])+1 for row in rows[:item.line-1])
    if current!=rows[item.line-1][0]:
        if current.count(item.quote)!=1 or rows[item.line-1][0].count(item.quote)!=1:
            return
        start = current.index(item.quote)
    for pattern in (RATIO,COUNT_RATE,SURVEY):
        m = pattern.match(current,start)
        if not m or m[0]!=item.quote:
            continue
        a,b,reported = map(Decimal,m.groups())
        if pattern is not RATIO:
            a,b = b,a
        if not b or a>b:
            return
        value = (100*a/b).quantize(reported,rounding=ROUND_HALF_UP)
        if value!=reported:
            return f"{value}%",current[:m.start(3)]+str(value)+current[m.end(3):]


def recheck(db, key, expected, source=b""):
    parent,data = _lock_latest(db,key)
    vid = parent["id"]
    edits = edits_for(db,vid)
    if not edits or edits!=expected:
        raise ValueError("暂存的修改已变化，请刷新后重新核对。")
    if (data.get("research") or {}).get("provided") and not source:
        raise ValueError("请重新选择上一稿的核对数据 CSV。")
    if data.get("source_digest") and sha256(source).hexdigest()!=data["source_digest"]:
        raise ValueError("核对数据与上一稿不同。更换数据请用「上传修改稿」。")
    if data["filetype"]=="docx":
        raw = original(db,vid)
        if not raw:
            raise ValueError("这份历史稿未保存 Word 原件，请上传修改稿。")
        raw = word_copy(raw,data["rows"],edits=edits)
        if len(raw)>8_000_000:
            raise ValueError("修改稿超过 8 MB，请减小文件后上传。")
        rows,tables = extract_doc(raw)
        kind = "docx"
    else:
        rows,tables,raw,kind = read_manuscript(None,edited_text(data,edits))
    pid,new,_ = save(db,parent["project"],parent["name"],parent["field"],rows,tables,raw,kind,
                     version_profile(data),content=data["content"],formatting=data["formatting"],
                     source=source,revision_of=vid)
    identity = tuple(db.execute("SELECT project,digest,created FROM versions WHERE id=?",(new,)).fetchone())
    return (key[0],new,identity), rows


def comment_entries(items, states, include_verified=False):
    entries = []
    for item in items:
        review = states.get(item.key,Review())
        if review.status=="已核实" and not include_verified:
            continue
        lines = [f"{item.kind} · {review.status} · {item.location}"]
        if item.source:
            lines.append("比对来源　"+item.source)
        lines.append(item.evidence)
        if review.note:
            lines.append("作者备注　"+review.note)
        entries.append((item,"\n".join(lines)))
    return entries


def comparable(old, new):
    """Avoid crediting a skipped AI or CSV check as a resolved finding."""
    same_csv = old.get("source_digest") and old["source_digest"]==new.get("source_digest")
    def rules(data):
        return {**data,"issues":[x for x in data["issues"] if not x[1].startswith(("AI 跨章节","AI 跨段"))
                                 and (same_csv or x[1]!="与核对数据不一致")]}
    return rules(old),rules(new)


def revision_summary(old, new):
    old,new = comparable(old,new)
    before,after = (Counter((kind,quote) for _,kind,quote,_ in data["issues"]) for data in (old,new))
    return sum((before & after).values()),sum((before-after).values()),sum((after-before).values())
