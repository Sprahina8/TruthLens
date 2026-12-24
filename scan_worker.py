"""Background scans for the local Streamlit server. Each explicit run owns one snapshot."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
import logging
from threading import Lock
from uuid import uuid4

import project_store as store
from project_store import database, latest, overlap
from paper_upload import scan_layout, word_scan, cell_label

MODES = {"fast":"快速联网", "deep":"深度联网", "offline":"仅本机"}
_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="paper-scan")
_lock = Lock()
_jobs = {}


def scan_status(key):
    with _lock:
        return "running" if key in _jobs else ""


def recover_interrupted(key):
    """Only the single local server's in-memory queue can own a pending scan."""
    path, vid, identity = key
    with _lock:
        if key in _jobs:
            return
        with database(path) as db:
            db.execute("""UPDATE scan_meta SET state='interrupted' WHERE state='running'
                AND scan IN (SELECT s.id FROM scans s JOIN versions v ON s.version=v.id
                WHERE v.id=? AND v.project=? AND v.digest=? AND v.created=?)""",(vid,*identity))


def _evaluate(paper,field,mode,previous,cells=()):
    cache,stats={},{}
    opts = {"fast":{}, "offline":{"local_only":True}, "deep":{"deep":True,"local_semantics":True,"semantic_cache":cache}}
    try:
        sources,links,notes,coverage = store.discover_scope(paper,field,**opts[mode])
    except (ValueError,OSError) as error:
        sources,links,notes,coverage = [],{},[str(error) if type(error) is ValueError else "检索失败，请重试。"],[]
    if not sources:
        return "failed",dict(notes=notes or ["没有可比对的文本，请调整检索方式。"])
    semantic,semantic_note = [],""
    if mode=="deep":
        try:
            from local_semantic import local_review
            semantic,semantic_note = local_review(paper,sources,cache=cache,stats=stats)
        except Exception:
            semantic_note = "本地语义模型不可用，已保留逐字结果，未调用在线模型。"
    partial = any(flag in note for note in [*notes,semantic_note]
                  for flag in ("失败","不可用","未执行","未取得","超过 20 万","少于 13","候选超过上限"))
    result = dict(sources=sources,links=links,coverage=coverage,notes=notes,
                  fresh=overlap(paper,sources,cells),semantic=semantic,semantic_note=semantic_note,semantic_stats=stats)
    if previous.get("sources") and previous.get("mode","fast")==mode and not previous.get("cached"):
        result.update(baseline_sources=previous["sources"],baseline_coverage=previous.get("coverage"),
                      baseline=overlap(paper,previous["sources"],cells))
    return ("partial" if partial else "done"),result


def _manuscript(key,rows):
    path,vid,identity = key
    with database(path) as db:
        version = db.execute("""SELECT v.payload,w.body FROM versions v
            LEFT JOIN word_originals w ON w.version=v.id
            WHERE v.id=? AND v.project=? AND v.digest=? AND v.created=?""",(vid,*identity)).fetchone()
    if not version:
        raise ValueError("稿件已删除，请返回工作台。")
    if version["body"]:
        return word_scan(version["body"],expected_rows=rows)
    # Legacy snapshots have grids, but not their original positions or paragraph runs.
    grids = json.loads(version["payload"]).get("tables",[])
    parts = [(len(rows),t,r,c,-1,cell) for t,grid in enumerate(grids,1)
             for r,row in enumerate(grid,1) for c,cell in enumerate(row,1) if cell]
    return scan_layout(rows,parts)[0],parts


def start_scan(key, rows, field, previous_version, mode="fast"):
    path, vid, identity = key
    if mode not in (*MODES,"skip"):
        raise ValueError("请选择有效的查重方式。")
    paper,parts = _manuscript(key,rows) if mode!="skip" else ("",[])
    token = uuid4().hex
    state, result = "running", {}
    if mode=="skip":
        state = "skipped"
    elif sum(c.isalnum() for c in paper)<13:
        state,result = "short",{"notes":["逐字查重至少需要 13 个有效字符，请补充正文。"]}

    def run():
        try:
            with database(path) as db:
                prior = latest(db, previous_version) if previous_version else {}
            cells = []
            if parts:
                cells = [(a,a+len(parts[line-len(rows)-1][-1]),cell_label(cell))
                         for a,line,cell in scan_layout(rows,parts)[1] if cell]
            status, report = _evaluate(paper,field,mode,prior,cells)
            if parts:
                report["table_parts"] = parts
                count = sum(c.isalnum() for part in parts for c in part[-1])
                note = f"本次查重包含表格文字 {count} 个有效字符，单元格之间独立匹配。"
                if parts[0][4]==-1:
                    note += "历史稿仅保留表格内容，按表号附在正文之后，无法还原原始版面。"
                report.setdefault("notes",[]).append(note)
            encoded = json.dumps(report,ensure_ascii=False)
        except Exception:
            logging.getLogger(__name__).exception("Paper scan failed")
            status,encoded = "failed",json.dumps({"notes":["查重任务遇到错误，请重试。"]})
        with database(path) as db:
            # A deleted project may have had its integer IDs reused.
            changed = db.execute("""UPDATE scan_meta SET state=? WHERE scan=? AND token=?
                AND state='running'""",(status,rid,token))
            if changed.rowcount:
                db.execute("UPDATE scans SET result=? WHERE id=? AND version=?",(encoded,rid,vid))

    def finished(future):
        with _lock:
            _jobs.pop(key,None)
        if future.exception():
            logging.getLogger(__name__).error("Cannot save scan",exc_info=future.exception())

    with _lock:
        if key in _jobs and state=="running":
            return _jobs[key]
        with database(path) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT project,digest,created FROM versions WHERE id=?",(vid,)).fetchone()
            if not row or tuple(row)!=identity:
                raise ValueError("稿件已删除，请返回工作台。")
            rid = db.execute("INSERT INTO scans(version,result) VALUES(?,?)",
                             (vid,json.dumps(result))).lastrowid
            db.execute("INSERT INTO scan_meta VALUES(?,?,?,?,?)",
                       (rid,mode,state,datetime.now().isoformat(timespec="seconds"),token))
        if state!="running":
            return rid
        _jobs[key] = rid
        try:
            job = _pool.submit(run)
        except RuntimeError:
            _jobs.pop(key,None)
            return rid
    job.add_done_callback(finished)
    return rid
