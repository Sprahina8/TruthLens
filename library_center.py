"""Local, explicitly saved sources and report snapshots."""
from datetime import datetime
from hashlib import sha256
from types import SimpleNamespace
import json
import sqlite3
from xml.etree import ElementTree as ET
from zipfile import BadZipFile

import streamlit as st

from source_scope import validate_material
from project_store import database
from discovery import read_group
from source_identity import text_key
from report_export import downloads
from report_evidence import reference_text
from citation_audit import audit_references
from chinese_journals import coverage as journal_coverage
from collections import Counter
import chinese_fulltext
import chinese_journals
from chinese_sources import JOURNALS, issue_url
import research_archives as archives


def digest(text):
    return sha256(text.encode()).hexdigest()


def stamp():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def add_source(name,text,url="",record=None):
    validate_material(text)
    normalized = text_key(text)
    with database() as db:
        # Backfill legacy rows only when saving. Never replace a user's saved original.
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS personal_text_keys(
            source INTEGER PRIMARY KEY REFERENCES personal_sources ON DELETE CASCADE,
            normalized TEXT NOT NULL)""")
        missing = db.execute("""SELECT s.id,s.body FROM personal_sources s
            LEFT JOIN personal_text_keys k ON k.source=s.id WHERE k.source IS NULL""")
        db.executemany("INSERT INTO personal_text_keys VALUES (?,?)",
                       ((row["id"], text_key(row["body"])) for row in missing))
        if db.execute("SELECT 1 FROM personal_text_keys WHERE normalized=?", (normalized,)).fetchone():
            return False
        inserted=db.execute("""INSERT OR IGNORE INTO personal_sources(title,body,url,digest,created)
            VALUES (?,?,?,?,?)""",(name.strip()[:300] or "自备资料",text,url,digest(text),stamp()))
        if inserted.rowcount:
            db.execute("INSERT INTO personal_text_keys VALUES (?,?)", (inserted.lastrowid, normalized))
        if inserted.rowcount and record:
            db.execute("INSERT INTO personal_records VALUES (?,?,?,?,?,?)",
                       (inserted.lastrowid,record.provider,record.identifier,record.doi or "",record.kind,record.title))
        return bool(inserted.rowcount)


def source_choices():
    try:
        with database() as db:
            return {f"{row['id']} · {row['title']}":row["id"] for row in db.execute(
                "SELECT id,title FROM personal_sources ORDER BY id DESC")}
    except (OSError,sqlite3.Error):
        st.warning("本机文献库暂时无法读取，仍可直接粘贴或上传资料。")
        return {}


def fetch_source(uid):
    with database() as db:
        return db.execute("""SELECT * FROM personal_sources s LEFT JOIN personal_records r
                             ON s.id=r.source WHERE s.id=?""",(uid,)).fetchone()


def add_saved_material(materials,label,uid):
    item=fetch_source(uid)
    if not item:
        materials.notes.append(f"已跳过指定资料「{label}」，该文献已移除。")
    elif item["provider"]:
        attribution, aliases = "", ()
        if item["provider"]==chinese_fulltext.PROVIDER:
            found = chinese_fulltext.search(item["url"], 1)
            if found:
                attribution, aliases = found[0].attribution, found[0].aliases
        rec=SimpleNamespace(provider=item["provider"],identifier=item["identifier"],doi=item["doi"],
                            kind=item["kind"],title=item["original_title"],url=item["url"],label="个人库 · "+label,
                            attribution=attribution, aliases=aliases)
        materials.add_record(rec,item["body"])
    else:
        materials.add_custom("个人库 · "+label,item["body"],item["url"])


def save_snapshot(title,html,summary,sources):
    scope=digest(json.dumps(sorted(digest(body) for _,body in sources)))
    with database() as db:
        return db.execute("""INSERT INTO match_reports(title,created,scope,summary,html)
            VALUES (?,?,?,?,?)""",(title[:100],stamp(),scope,json.dumps(summary,ensure_ascii=False),html)).lastrowid


def save_panel(paper,html,summary,sources):
    with st.form("archive_match"):
        name=st.text_input("报告名称",value=paper.strip().splitlines()[0][:55],
                           max_chars=100,key="archive_title")
        st.caption("点击保存后，原文、匹配证据、修改建议、复核标记和引文选择会存入本机报告中心。试改文字不会写入报告。")
        if st.form_submit_button("保存到报告中心"):
            try:
                uid=save_snapshot(name.strip() or "论文查重",html,summary,sources)
                st.success(f"已保存第 {uid} 份报告。可在报告中心查看或比较。")
            except (OSError,sqlite3.Error):
                st.warning("本机报告中心暂时无法写入，请先下载报告。")


def local_search(papers, fields):
    st.caption("仅在本机搜索。输入题名、作者、关键词、正文片段、PMCID、DOI 或原文链接。多个词用空格隔开。")
    query = st.text_input("检索中文全文", key="local_query", max_chars=300,
                          placeholder="例如　人工智能 教学", label_visibility="collapsed")
    left, right = st.columns(2)
    field = left.selectbox("学科方向", ["全部方向", *sorted(fields)])
    scope = "" if field == "全部方向" else field
    publications = {JOURNALS[p.get("journal", "ccl")] for p in papers}
    names = sorted(name for subject, name in publications if not scope or subject == scope)
    name = right.selectbox("期刊或会议", ["全部刊物", *names])
    journal = "" if name == "全部刊物" else name
    if not query.strip() and not (scope or journal):
        return
    if query.strip():
        rows = chinese_fulltext.search_rows(query, field=scope, journal=journal, require_all=True)
    else:
        allowed = {journal} if journal else set(names)
        rows = [p for p in papers if JOURNALS[p.get("journal", "ccl")][1] in allowed]
    if not rows:
        st.info("当前范围内没有同时匹配的论文。可减少关键词或放宽学科、刊物筛选。")
        return
    st.caption(f"找到 {len(rows):,} 篇，已合并重复来源。")
    by_url = {row["url"]: row for row in rows}
    url = st.selectbox("选择论文查看原文片段", list(by_url),
                       format_func=lambda u: by_url[u]["title"] + " · " + by_url[u]["authors"])
    row = by_url[url]
    rec = chinese_fulltext.record(row)
    st.caption(rec.attribution + (f" · DOI {rec.doi}" if rec.doi else ""))
    st.text(chinese_fulltext.snippet(row["body"], query))
    if len(row["_versions"]) > 1:
        st.dataframe([{"题名": title, "作者": authors, "DOI": doi, "原文": link}
                      for _, link, doi, title, authors, _ in row["_versions"]],
                     hide_index=True, column_config={"原文":st.column_config.LinkColumn(display_text="查看")})
    left, right = st.columns(2)
    left.link_button("打开原刊页面", rec.url)
    if right.button("加入个人文献库", key="save_local_paper"):
        try:
            created = add_source(rec.label, rec.full_text, rec.url, rec)
            st.success("已保存，可在论文查重中选择。" if created else "这篇全文已在个人文献库中。")
        except (ValueError, sqlite3.Error, OSError):
            st.warning("未能保存文献，请检查本机文献库。")


def local_abstracts(indexed):
    from academic_db import Record
    st.caption("仅查本机已收录的摘要。可按刊名浏览，或输入题名、关键词、DOI 检索。")
    query = st.text_input("检索中文摘要", key="abstract_query", max_chars=300,
                          placeholder="例如　图像识别", label_visibility="collapsed")
    journal = st.selectbox("按刊名筛选", ["全部期刊", *sorted(item["期刊"] for item in indexed)])
    if journal == "全部期刊":
        journal = ""
    if not query.strip() and not journal:
        return
    records = {}
    for uid, title, url, abstract, doi in chinese_journals.search(query, limit=51, journal_name=journal):
        records[uid] = Record(chinese_journals.PROVIDER, uid, title, url, abstract, doi)
    if not records:
        st.info("所选范围内没有找到摘要，可改用更短的关键词或切换期刊。")
        return
    if len(records)>50:
        st.caption("当前显示前 50 条，可用刊名或更具体的关键词缩小范围。")
    uid = st.selectbox("选择论文查看摘要", list(records)[:50], format_func=lambda key: records[key].title)
    item = records[uid]
    st.caption(f"DOI {uid} · 本条仅含摘要")
    st.text(chinese_fulltext.snippet(item.abstract, query, 580))
    full = chinese_fulltext.search(uid, 1)
    if full:
        use_body = st.checkbox("本机也有同一 DOI 的全文，保存时使用全文", value=True, key="body_"+uid)
        if use_body:
            item = full[0]
            st.caption(item.attribution)
    left, right = st.columns(2)
    left.link_button("查看原始文献", item.url)
    if right.button(f"保存{item.kind}至个人库", key="save_abstract"):
        try:
            created = add_source(item.label, item.full_text or item.abstract, item.url, item)
            st.success("已保存到个人文献库。" if created else "这份文本已经保存。")
        except (ValueError, sqlite3.Error, OSError):
            st.warning("未能保存文献，请检查本机文献库。")


def library_page():
    from paper_ui import academic_search
    from paper_upload import PAPER_TYPES, read_upload
    st.title("文献中心")
    st.caption("检索公开文献或保存有权使用的资料。查重时可从个人文献库选择。")
    panel=st.container(key="editor_panel")
    with panel:
        online,local,audit=st.tabs(["公开文献检索","个人文献库","引用核查"])
        with online:
            papers,rejected=chinese_fulltext.inventory()
            counts=Counter((p.get("journal","ccl"),p["volume"]) for p in papers)
            fields=Counter()
            for (key,_),n in counts.items():
                fields[JOURNALS[key][0]]+=n
            indexed=journal_coverage()
            if papers or indexed:
                st.subheader("本机中文文献")
                modes = (["论文全文"] if papers else []) + (["期刊摘要"] if indexed else [])
                mode = st.radio("检索范围", modes, horizontal=True, label_visibility="collapsed")
                if mode == "论文全文":
                    local_search(papers, fields)
                else:
                    local_abstracts(indexed)
            with st.expander(f"中文开放论文全文 · {len(papers):,} 篇 · {len(fields)} 个方向"):
                st.caption("按期刊或会议的主要方向归类。自动查重会筛查所有方向，筛选仅影响下表。")
                if rejected:
                    st.warning(f"{rejected} 项未通过完整性校验，已跳过。")
                if papers:
                    st.write("　·　".join(f"{f} {n} 篇" for f,n in fields.most_common()))
                    field=st.selectbox("按学科查看",["全部方向",*sorted(fields)])
                    st.dataframe([{"期刊或会议":JOURNALS[k][1],"卷期或年份":v,"收录篇数":n,"来源":issue_url(k,v)}
                                  for (k,v),n in sorted(counts.items())
                                  if field=="全部方向" or JOURNALS[k][0]==field],hide_index=True,width="stretch",
                                  column_config={"来源":st.column_config.LinkColumn("来源",display_text="查看原刊")})
                    st.caption("比对来自原刊 PDF 和 PubMed Central（PMC）全文 XML 的文字。PMC 按出版年份分组。图像、公式及排版可能缺失。多篇命中同一位置只计一次。")
                    st.link_button("查看 CC BY 4.0 许可",chinese_fulltext.LICENSE)
                    if any(p["license"]==chinese_fulltext.LICENSE_3 for p in papers):
                        st.link_button("查看 CC BY 3.0 许可",chinese_fulltext.LICENSE_3)
                else:
                    st.info("本机暂无中文论文全文索引。")
            with st.expander(f"中文期刊公开摘要 · {len(indexed)} 本期刊 · {sum(r['已索引期数'] for r in indexed)} 期 · {sum(r['去重摘要'] for r in indexed):,} 条"):
                extra = sum(r["OpenAlex 补充"] for r in indexed)
                st.caption(f"其中 {extra:,} 条为 OpenAlex 按篇补充的中文摘要，未计为完整期次。"
                           "自动查重会检索该索引。也可在下方跨库检索中只选「中文期刊公开摘要」，按题名、关键词或 DOI 查询。")
                if indexed:
                    st.dataframe(indexed,hide_index=True,width="stretch")
            indexed_archives=archives.inventory(archives.snapshot())
            if indexed_archives:
                with st.expander(f"ChinaXiv 与高校机构库 · {len(indexed_archives):,} 条本机摘要"):
                    by_source=Counter(r.title.split(" · ",1)[0] if r.provider==archives.CAMPUS
                                      else r.provider for r in indexed_archives)
                    st.write("　·　".join(f"{k} {n:,} 条" for k,n in by_source.most_common()))
                    st.caption("上述摘要可离线比对，与期刊和全文可能重叠。下方跨库检索还可单独选择台湾大学学术典藏。")
            st.subheader("跨库检索")
            academic_search()
            found=st.session_state.get("academic_records",{})
            if found:
                sel=st.selectbox("候选文献",list(found))
                rec=found[sel]
                if getattr(rec,"attribution",""):
                    st.caption(rec.attribution)
                st.text((rec.full_text or rec.abstract)[:900] or "该来源需要另行读取正文或节选。")
                if rec.url.startswith(("https://","http://")):
                    st.link_button("查看来源",rec.url)
                if st.button("保存选中文献到本机"):
                    try:
                        notes = []
                        group = st.session_state.get("academic_groups", {}).get(sel, [rec])
                        record,body=read_group(group, notes)
                        for note in notes:
                            st.caption(note)
                        created=add_source(record.label,body,record.url,record)
                        st.success("已保存文献。" if created else "相同文本已在库中。")
                    except (ValueError,OSError,KeyError,ET.ParseError,sqlite3.Error):
                        st.warning("未能读取可比对的资料，请改选其他文献。")
        with local:
            with st.form("add_material",clear_on_submit=True):
                name=st.text_input("资料名称",max_chars=100)
                text=st.text_area("粘贴文献正文",height=120)
                file=st.file_uploader("或上传资料",type=PAPER_TYPES,max_upload_size=32)
                if st.form_submit_button("保存到个人文献库",type="primary"):
                    try:
                        if file and text.strip():
                            raise ValueError("请只选择一种输入方式。")
                        notes=[]
                        body=read_upload(file,notes=notes) if file else text
                        for note in notes:
                            (st.warning if "读取提示" in note else st.caption)(note)
                        created=add_source(name or (file.name if file else "粘贴文献"),body)
                        st.success("已保存到本机。" if created else "相同文本已在库中。")
                    except sqlite3.Error:
                        st.warning("本机文献库暂时无法写入，请稍后再试。")
                    except ValueError as exc:
                        st.warning(str(exc) or "请提供至少 13 个有效字符、最多 20 万字符的资料。")
                    except (KeyError,RuntimeError,ET.ParseError,OSError,BadZipFile):
                        st.warning("请粘贴或上传一份可读资料，至少 13 个有效字符，最多 20 万字符。")
            choices=source_choices()
            if choices:
                pick=st.selectbox("已保存的资料",list(choices))
                row=fetch_source(choices[pick])
                if row:
                    st.caption(f'{row["created"]} · {len(row["body"])} 字符')
                    st.text(row["body"][:1200])
                    if row["url"].startswith(("https://","http://")):
                        st.link_button("打开原文",row["url"])
                    remove("personal_sources",row["id"])
            else:
                st.caption("还没有保存资料。")
        with audit:
            with st.form("verify_refs"):
                refs=st.text_area("每条文献单独一行，可直接填写 DOI",height=150)
                st.caption("最多向 Crossref 发送 8 条题录或 DOI。主张与摘要的核查在深度查重中开启。")
                if st.form_submit_button("核查文献记录"):
                    rows,note=audit_references("参考文献\n"+refs)
                    st.caption(note)
                    for row in rows:
                        st.text(reference_text(row))
                        if row.get("url"):
                            st.link_button("打开来源",row["url"])


def remove(table,uid):
    label="资料" if table=="personal_sources" else "报告"
    with st.popover("删除本机"+label):
        st.caption("删除后无法恢复。")
        if st.button("确认删除"+label,key=f"del_{table}_{uid}"):
            with database() as db:
                if table=="personal_sources":
                    db.execute("DELETE FROM personal_sources WHERE id=?",(uid,))
                else:
                    db.execute("DELETE FROM match_reports WHERE id=?",(uid,))
                    st.session_state.pop("export_pdf_history",None)
            st.rerun()


def report_page():
    st.title("报告中心")
    st.caption("这里展示在论文查重页手动保存的报告。工作台项目仍保留各自的版本记录。")
    try:
        with database() as db:
            rows=db.execute("SELECT id,title,created,scope,summary FROM match_reports ORDER BY id DESC").fetchall()
    except (OSError,sqlite3.Error):
        st.warning("本机报告中心暂时无法读取，请检查本机存储权限后重试。")
        return
    if not rows:
        st.info("查重完成后点击「保存到报告中心」，即可在这里查看历史和对比两稿。")
        return
    entries={f'{r["id"]} · {r["title"]}　{r["created"]}':r for r in rows}
    with st.container(key="editor_panel"):
        pick=st.selectbox("查看报告",list(entries))
        row=entries[pick]
        info=json.loads(row["summary"])
        with database() as db:
            result=db.execute("SELECT html FROM match_reports WHERE id=?",(row["id"],)).fetchone()
        if not result:
            return
        a,b=st.columns(2)
        a.metric("总重复率",f'{info["hits"]/info["total"]:.2%}')
        body=info["body"]
        b.metric("正文重复率",f'{body["hits"]/body["total"]:.2%}' if body["total"] else "未能计算")
        st.caption(info["rule"])
        if "locations" in info:
            progress=f'保存时已复核文字重合 {info["reviewed"]} / {info["locations"]} 处'
            if info.get("semantic_count"):
                progress+=f' · 语义线索 {info.get("semantic_reviewed",0)} / {info["semantic_count"]} 条'
            st.caption(progress+" · 详见完整报告中的修改建议")
        if len(rows)>1:
            baseline=st.selectbox("选择对照报告",[name for name in entries if name!=pick])
            other=entries[baseline]
            old=json.loads(other["summary"])
            if other["scope"]!=row["scope"] or old["rule"]!=info["rule"]:
                st.warning("两份报告的来源文本或匹配方式不同，不能直接归因于稿件修改。")
            else:
                diff=100*(info["hits"]/info["total"]-old["hits"]/old["total"])
                st.write(f"与对照报告相比，总重复率变化 {diff:+.2f} 个百分点。")
            st.dataframe([{"报告":name,"重合字符":item["hits"],"全文字符":item["total"],
                           "总重复率":f'{item["hits"]/item["total"]:.2%}',
                           "扣除已确认引用和文献列表后":f'{item["retained"]/item["total"]:.2%}'}
                          for name,item in [(pick,info),(baseline,old)]],hide_index=True)
        downloads(result[0],"history")
        with st.expander("展开已保存的完整报告"):
            import streamlit.components.v1 as components
            components.html(result[0].replace("body{max-width","body{background:white;max-width"),height=660,scrolling=True)
        remove("match_reports",row["id"])
