from hashlib import sha256
from html import escape
import json
from pathlib import Path
from time import monotonic_ns
from zipfile import BadZipFile
from xml.etree import ElementTree as ET

import streamlit as st
from academic_db import SOURCE_DESCRIPTIONS
from discovery import FIELDS, QUICK_LIMIT, DEEP_LIMIT
from proofreading_ui import render_standard_picker, render_template, standard_label
from project_store import CONTENT_RULES, version_profile, scan_history, read_scan
from manuscript_ui import reader, marked
from author_review import (STATUSES, findings, history, init_review, last_position,
                           remember_position, save_review, sync_reviews)
from proofreading import read_manuscript
from paper_upload import PAPER_TYPES
from research_ui import source_picker, evidence, ai_panel
from project_store import database, database_path, save, latest, changes, read_version
from scan_worker import scan_status, start_scan, recover_interrupted, MODES
from source_scope import render_workbench_scope, report_rate
from format_profiles import GENERAL, PROFILES
from report_validation import validation_cases
from revision_ui import render_edit, revision_result
from report_evidence import semantic_summary, common_panel
from match_guidance import suggestion
from manuscript_revision import comparable
from plagiarism_skill import BIB


def source_advice(item):
    bib = BIB.fullmatch(item.section.strip())
    action,advice = suggestion(item.quote,item.section,table=bool(item.cell),kind=item.kind,
                               citation="文献列表" if bib else "")
    st.markdown(f"**{action}**　{advice}")


def original_excerpt(data, item):
    paper = item.cell_text if item.cell else "\n".join(row[0] for row in data["rows"])
    start = item.offset
    end = start + len(item.quote)
    left = paper.rfind("\n", 0, start) + 1
    right = paper.find("\n", end)
    right = len(paper) if right < 0 else right
    excerpt = escape(paper[left:start]) + "<mark>" + escape(paper[start:end]) + "</mark>" + escape(paper[end:right])
    st.html('<article class="tl-paper"><div class="excerpt">' + excerpt + "</div></article>")


def chapter_report(vid, data, report, old_id, old, previous, num, pages, params):
    items = findings(data, report)
    prior_items = findings(old, previous) if old else []
    with database() as db:
        init_review(db)
        if (old and (old["profile"],old["content"],old["formatting"]) !=
                (data["profile"],data["content"],data["formatting"])):
            prior_items = []
        if report.get("run_id"):
            prior_items = [f for f in prior_items if not f.source]
        reviews = sync_reviews(db, vid, items, old_id, prior_items)
        archived = [r for r in history(db, vid, items) if not r["item"].startswith("scan-")
                    and not (report.get("run_id") and r["source"])]
        cursor = last_position(db, version=vid)

    st.markdown("### 逐条复核")
    group = st.query_params.get("group", "")
    if group in ("format","content"):
        show_format = group == "format"
        if show_format:
            format_details(data)
        formats = {tuple(data["issues"][i]) for i in data["format_indices"]}
        items = [item for item in items if not item.source and
                 ((item.line,item.kind,item.quote,item.evidence) in formats) == show_format]
        st.caption("格式检查" if show_format else "论文内容问题")
    if archived:
        with st.expander(f"查看已离开本次结果的复核记录（{len(archived)}）"):
            index = st.selectbox("历史记录", range(len(archived)), key=f"archive_{vid}",
                format_func=lambda i: f"第 {archived[i]['line']} 段 · {archived[i]['kind']} · {archived[i]['quote'][:35]}")
            record = archived[index]
            reader("当时的原文", escape(record["quote"]), record["status"], escape(record["evidence"]))
            if record["note"]:
                st.text(record["note"])
    if not items:
        if not group:
            with database() as db:
                remember_position(db, vid, "")
        st.info("当前已完成的检查中没有待定位的问题。")
        return

    counts = {s: 0 for s in STATUSES}
    for item in items:
        counts[reviews[item.key].status] += 1
    st.progress(counts["已核实"]/len(items),text="　·　".join(f"{s} {n}" for s,n in counts.items()))
    if counts["已核实"] == len(items):
        st.success("当前列表的问题都已核实。")
    pending_only = st.checkbox("只看待处理问题", key=f"pending_{vid}")
    visible = [i for i in items if not pending_only or reviews[i.key].status != "已核实"]
    if not visible:
        st.caption("取消筛选即可回看已核实的问题。")
        return

    restored = next((i for i in visible if cursor and i.key == cursor[2]), None)
    requested = st.query_params.get("issue")
    target = next((item for item in visible if item.key == requested), None)
    default = target or restored or next((i for i in visible if reviews[i.key].status != "已核实"), visible[0])
    chapters = list(dict.fromkeys(i.section for i in visible))
    picker_key = f"section_{vid}"
    key = f"finding_{vid}"
    jump_key = f"review_jump_{vid}"
    jump = st.session_state.pop(jump_key, None)
    destination = next((item for item in visible if item.key == jump), None)
    if destination:
        default = destination
        st.session_state[picker_key] = default.section
        st.session_state[key] = default.key
    # Apply an explicit deep link once, without overriding later reader choices.
    route = (group, requested)
    changed_route = st.session_state.get(f"issue_route_{vid}") != route
    st.session_state[f"issue_route_{vid}"] = route
    if st.session_state.get(picker_key) not in chapters or (not destination and changed_route and target):
        st.session_state[picker_key] = default.section
    section = st.selectbox("按章节查看", chapters, key=picker_key)
    options = {i.key: i for i in visible if i.section == section}
    if st.session_state.get(key) not in options or (not destination and changed_route and target):
        st.session_state[key] = default.key if default.key in options else next(iter(options))
    selected = st.selectbox("定位问题", list(options), key=key,
        format_func=lambda k: f"{options[k].location} · {options[k].kind} · {options[k].quote[:36]}")
    item = options[selected]
    position = visible.index(item)
    next_item = visible[position + 1] if position + 1 < len(visible) else None
    st.caption(f"第 {position + 1} 条 / 共 {len(visible)} 条")
    review = reviews[selected]
    with database() as db:
        remember_position(db, vid, selected)
    original = marked(item.context, item.start, item.end) if item.end > item.start >= 0 else escape(item.context)
    reader(f"{item.location} · 原文", original, item.source or item.kind, escape(item.evidence))
    if item.source:
        source_advice(item)
    if item.cell:
        st.caption("表格请在 Word 中修改后上传复检。")
    st.page_link(pages["edit"],label="导出表格批注 →" if item.cell else "修改这一段 · Word 批注 →",
                 query_params={**params,"issue":item.key})
    with st.expander("展开原文"):
        original_excerpt(data, item)
    if review.previous_status:
        st.caption(f"原文或检查依据较上一稿有变化。上一稿的判断为「{review.previous_status}」。")
        if review.previous_evidence and review.previous_evidence != item.evidence:
            with st.expander("上一稿的检查依据"):
                st.text(review.previous_evidence)
        if review.previous_note:
            st.text(review.previous_note)
    elif review.origin_version:
        st.caption(f"沿用第 {num - 1} 稿的复核记录。")
    draft_key = f"review_draft_{vid}_{selected}"
    saved_status, saved_note = st.session_state.get(draft_key, (review.status, review.note))
    with st.form(f"review_{vid}_{selected}", enter_to_submit=False):
        with st.container(horizontal=True):
            go_back = st.form_submit_button("← 上一条", disabled=position == 0)
            go_next = st.form_submit_button("下一条 →", disabled=next_item is None)
        status = st.radio("作者判断", STATUSES, index=STATUSES.index(saved_status), horizontal=True)
        note = st.text_area("复核备注或证据出处", value=saved_note, height=90,
                            placeholder="例如：已核对表 2，分母为 120。")
        with st.container(horizontal=True):
            save_and_next = st.form_submit_button("保存并看下一条", type="primary", disabled=next_item is None)
            save_here = st.form_submit_button("保存本条复核")
    if save_here or save_and_next:
        with database() as db:
            save_review(db, vid, item, status, note)
        st.session_state.pop(draft_key, None)
        st.toast("本条复核已保存")
        if save_and_next:
            st.session_state[jump_key] = next_item.key
        elif pending_only and status == "已核实" and next_item:
            st.session_state[jump_key] = next_item.key
        st.rerun()
    if go_back or go_next:
        st.session_state[draft_key] = (status, note)
        st.session_state[jump_key] = visible[position - 1].key if go_back else next_item.key
        st.rerun()


def home(pages):
    with database() as db:
        init_review(db)
        recent = last_position(db)
        projects = db.execute("""SELECT p.id,p.name,p.field,v.id AS vid,v.num AS n,v.created AS updated,
            (SELECT count(*) FROM paragraph_edits WHERE version=v.id) AS edits,
            (SELECT m.state FROM scan_meta m WHERE m.scan=(SELECT max(id) FROM scans WHERE version=v.id)) AS state
            FROM projects p JOIN versions v ON v.project=p.id
            WHERE v.num=(SELECT max(num) FROM versions WHERE project=p.id)
            ORDER BY updated DESC,p.id DESC""").fetchall()
    fallback = {"p":projects[0]["id"]} if projects else {}
    resume = {"p":recent[0], "v":recent[1], "issue":recent[2]} if recent else fallback
    if recent and recent[2].startswith("scan-"):
        resume["r"] = recent[2].split("-")[1]
    legacy = st.query_params.get("workspace")
    if legacy == "new" or (legacy == "resume" and not projects):
        st.switch_page(pages["new"])
    if legacy == "resume" and projects:
        st.switch_page(pages["issues"], query_params=resume)
    with st.container(key="hero"):
        st.html("""
            <h1>让每一处推理，<br>都有据可查<span>。</span></h1>
            <p>一次检查论文内容、格式和重复片段。</p>
        """)
        with st.container(horizontal=True, key="hero_actions"):
            with st.container(key="start_link", width="content"):
                st.page_link(pages["new"], label="检查新论文 →")
            if projects:
                st.page_link(pages["edit"], label="继续修改", query_params={"p":resume["p"]})
    with st.container(key="desk"):
        with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center",
                          key="desk_heading"):
            st.header("论文工作台", width="content")
            st.page_link(pages["validation"], label="查看检测样例与实测结果 →")
        if not projects:
            st.markdown("**暂无论文项目**")
            st.caption("点击上方「检查新论文」。项目保存后，可以在这里打开报告和继续复核。")
        visible = projects
        if len(projects)>=5:
            query = st.text_input("查找论文",placeholder="按项目名称或学科搜索",key="project_search",
                                  label_visibility="collapsed").strip().casefold()
            visible = [p for p in projects if query in (p["name"]+" "+p["field"]).casefold()]
            if not visible:
                st.info("没有找到匹配的论文。请换个关键词或清空搜索框。")
        if len(visible)>8:
            count = len(visible)
            page = st.selectbox("项目列表",range((count+7)//8),
                format_func=lambda n:f"第 {8*n+1}–{min(8*n+8,count)} 项，共 {count} 项",
                key="list_"+sha256(query.encode()).hexdigest()[:12])
            visible = visible[page*8:page*8+8]
        for item in visible:
            name = item["name"]
            with st.container(horizontal=True, horizontal_alignment="distribute", key=f"projectrow_{item['id']}"):
                route = {"p":item["id"],"v":item["vid"]}
                with st.container(key=f"projectinfo_{item['id']}"):
                    st.page_link(pages["project"],label=plain_label(name),query_params=route)
                    detail = f"第 {item['n']} 稿 · {item['updated'][:10]}"
                    if item["edits"]:
                        detail += f" · 已暂存 {item['edits']} 段"
                    if item["state"] in ("failed","interrupted","partial"):
                        detail += " · 查重"+STATES[item["state"]]
                    st.caption(detail)
                with st.container(horizontal=True,width="content",key=f"rowlinks_{item['id']}"):
                    st.page_link(pages["issues"],label="逐条复核",query_params=route)
                    st.page_link(pages["edit"],label="继续修改" if item["edits"] else "修改正文",query_params=route)


def plain_label(name):
    # Page link labels accept Markdown; project names must remain literal.
    import re
    return re.sub(r"([!-/:-@\[-\x60{-~])", r"\\\1", name)


def mode_picker(key, initial="fast"):
    modes = list(MODES)
    mode = st.radio("查重方式", modes, format_func=MODES.get, horizontal=True, key=key,
                    index=modes.index(initial) if initial in modes else 0)
    if mode=="offline":
        st.caption("仅检索本机中文论文全文、期刊摘要、预印本和高校机构库摘要，不联网。")
    elif mode=="deep":
        st.caption(f"本机比对全部中文指纹候选。向文献库发送学科、检索词、参考条目和正文词组（可能含表格文字），每库常规选读最多 {DEEP_LIMIT} 篇。另按章节补查，在本机逐段复核改写和跨语言重合。")
    else:
        st.caption(f"本机比对全部中文指纹候选。向文献库发送学科和检索词（可能来自表格），每库常规选读最多 {QUICK_LIMIT} 篇。")
    return mode


def draft_form(pages, project, profile=GENERAL, prior=None):
    draft_id = project["id"] if project else 0
    container_key = f"draft_input_{draft_id}"
    cache = f"paste_buffer_{draft_id}"
    field_key = f"manuscript_text_{draft_id}"
    tab_key = f"draft_mode_{draft_id}"
    def remember_text():
        st.session_state[cache] = st.session_state[field_key]
    def clear_text():
        st.session_state[field_key] = ""
        st.session_state.pop(cache,None)
    if cache in st.session_state and field_key not in st.session_state:
        st.session_state[field_key] = st.session_state[cache]
        if tab_key not in st.session_state and st.session_state[cache]:
            st.session_state[tab_key] = "粘贴正文"
    with st.container(key=container_key):
        upload_tab, paste_tab = st.tabs(("上传文件", "粘贴正文"), key=tab_key, on_change="rerun")
        with upload_tab:
            upload=st.file_uploader("论文文件",type=PAPER_TYPES,max_upload_size=32)
            st.caption("PDF 和扫描图片限 32 MB，逐页在本机提取文字，项目仅保存识别结果。其他文件限 8 MB。Word 保留原件，可检查版式和表格。")
            upload_feedback = st.empty()
        with paste_tab:
            text = st.text_area("粘贴正文", placeholder="粘贴论文正文，最多 20 万字符",key=field_key,
                                on_change=remember_text,label_visibility="collapsed",height=156)
            paste_feedback = st.empty()
            if text:
                with st.container(horizontal=True,horizontal_alignment="distribute",vertical_alignment="center"):
                    st.caption(f"{len(text):,} 字符 · 本次会话内保留")
                    with st.popover("清空正文"):
                        st.button("确认清空粘贴内容",on_click=clear_text)
        if project:
            field,name=project["field"],project["name"]
            st.caption(f"{name} · {field}。更换标准或本地检查项目会按不同稿件保存。")
            st.caption("上传后保留原稿，并与项目中最新一稿对照。请先在 Word 中确认并接受或拒绝修订。")
            if ((prior or {}).get("research") or {}).get("provided"):
                st.info("上一稿使用过 CSV。要复检相同数据，请在下方重新选择原文件。")
        with st.container(horizontal=True,key="center_checks"):
            content=st.checkbox("内容与数据",value=(prior or {}).get("content",True),key=f"content_{draft_id}")
            formatting=st.checkbox("格式与编号",value=(prior or {}).get("formatting",True),key=f"format_{draft_id}")
            match=st.checkbox("论文查重",value=(prior or {}).get("mode")!="skip",key=f"match_{draft_id}")
        source=None
        with st.expander("检测设置" + (" · 学科与名称" if not project else "") +
                         (" · 格式标准" if formatting else "") + (" · 数据核对" if content else "")):
            if not project:
                field=st.selectbox("学科",list(FIELDS),accept_new_options=True)
                name=st.text_input("项目名称",max_chars=100,placeholder="默认使用文件名或正文首行")
            if formatting:
                _, profile=render_standard_picker(profile,key_name=f"standard_{draft_id}",compact=True)
            if content:
                st.caption("本机复算数据、核对图表和研究结论。AI 跨章节审查可在报告中单独启动。")
                source=source_picker(draft_id)
        if formatting or source or (not project and name):
            st.caption(" · ".join(filter(None,(
                name if not project and name else "",standard_label(profile) if formatting else "",
                "已选 "+source.name if source else ""))))
        mode=mode_picker(f"mode_{draft_id}","offline" if project else "fast") if match else "skip"
        if not match:
            st.caption("本次仅在本机检查，稿件保存在这台电脑。")
        if not (content or formatting or match):
            st.warning("请至少选择一个检测项目。")
        submit = st.button("开始检测", type="primary", key=f"submit_draft_{draft_id}",
                           disabled=not (content or formatting or match),width="stretch")
        if submit:
            try:
                upload, text = (upload, "") if upload_tab.open else (None, text)
                if not upload and not text.strip():
                    raise ValueError("请上传论文或粘贴正文。")
                read_notes=[]
                with st.spinner("正在提取文字，扫描页将逐页识别…"):
                    rows,tables,raw,kind=read_manuscript(upload,text,notes=read_notes)
                title = name.strip() or (Path(upload.name).stem if upload else rows[0][0])[:80]
                with st.spinner("正在检查稿件并生成报告…"),database() as db:
                    pid,vid,_=save(db,project["id"] if project else None,title,field,rows,tables,raw,kind,
                                   profile,content=content,formatting=formatting,source=source.getvalue() if source else b"",
                                   read_notes=read_notes)
                    version=db.execute("SELECT project,digest,created,num FROM versions WHERE id=?",(vid,)).fetchone()
                    older=db.execute("SELECT id FROM versions WHERE project=? AND num=?",(pid,version["num"]-1)).fetchone()
                key = (database_path(),vid,tuple(version)[:3])
                rid = start_scan(key,rows,field,older[0] if older else None,mode)
                if text:
                    st.session_state.pop(cache,None)
                st.switch_page(pages["project"], query_params={"p":pid,"v":vid,"r":rid})
            except (ValueError,BadZipFile,KeyError,ET.ParseError,OSError) as exc:
                if source and isinstance(exc,ValueError) and any(s in str(exc) for s in ("CSV","核对数据")):
                    st.error(str(exc))
                    return
                feedback = upload_feedback if upload_tab.open else paste_feedback
                feedback.error(str(exc) if type(exc) is ValueError else "无法读取文档，请检查文件或粘贴正文。")
                target = '[data-testid="stFileUploader"] button' if upload_tab.open else "textarea"
                selector = json.dumps(f".st-key-{container_key} {target}")
                st.html(f"<script>requestAnimationFrame(() => document.querySelector({selector})?.focus())</script>"
                        f"<!-- {monotonic_ns()} -->", unsafe_allow_javascript=True)
    sources = st.expander(f"可检索的文库与知识库（{len(SOURCE_DESCRIPTIONS)} 个）",
                          key=f"available_sources_{draft_id}", on_change="rerun")
    if sources.open:
        with sources:
            st.caption(f"快速联网每库最多选读 {QUICK_LIMIT} 份，深度联网常规选读最多 {DEEP_LIMIT} 份并另行补查。实际覆盖以报告为准。")
            st.table([{"来源":provider,"可比对资料":description} for provider,description in SOURCE_DESCRIPTIONS.items()])
            st.page_link(pages["match"],label="按来源手动检索 →")


STATES = {"running":"正在检索", "done":"已完成", "skipped":"未选择", "short":"正文过短",
          "partial":"部分完成", "failed":"未能检查", "interrupted":"已中断"}


def scan_panel(pages, params, scan_key, data, field, previous_version, report, *, show_sources=False):
    path, vid, _ = scan_key
    state = report.get("state")
    mode = report.get("mode")
    if state=="running":
        @st.fragment(run_every=1)
        def progress():
            if scan_status(scan_key)!="running":
                st.rerun()
            st.metric("本次逐字重复率", "正在检索")
            st.caption(f"{MODES[mode]} · 可以先查看内容和格式结果。")
        progress()
        return
    value,scope = report_rate(report)
    parts = report.get("table_parts")
    if parts:
        st.caption(next((n for n in report.get("notes",[]) if n.startswith("本次查重包含表格文字")),"本次查重包含表格文字。"))
    elif data.get("tables") and report.get("fresh"):
        st.caption("这份记录未包含表格文字。重新查重可纳入表格。")
    if state=="skipped":
        value,scope = "未选择","可直接使用本稿补查。"
    elif state=="interrupted":
        value,scope = "已中断","上次任务没有完成，请重新查重。"
    elif state in ("short","failed"):
        scope = next((n for n in report.get("notes",[]) if "失败" in n or "请" in n),scope)
    elif state=="partial":
        scope = "部分完成 · "+scope
    if report.get("fresh") and not report.get("cached"):
        scope += "。仅限本次比对资料。"
    fresh = report.get("fresh") or {}
    common = fresh.get("common",[])
    similar = (report.get("semantic_stats") or {}).get("common",[])
    if show_sources and report and state not in ("skipped","interrupted","short"):
        render_workbench_scope(report)
        common_panel(common,similar,fresh.get("hits",0),fresh.get("total",0))
        if report.get("semantic_note"):
            st.caption(report["semantic_note"])
            st.write(f"语义候选及冲突 {len(report['semantic'])} 项，未计入逐字重复率。")
            semantic_summary(report.get("semantic_stats"),report["semantic"])
    else:
        st.metric("本次逐字重复率",value)
        st.caption(scope)
        if common or similar:
            st.caption(f"常见表述已单列，含 {len(common)} 处文字重合、{len(similar)} 条语义线索。可在「查看范围与来源」中核对。")
        for note in report.get("notes",[]):
            if note.startswith("中文索引初筛"):
                st.caption(note.split("。")[0]+"。")
        if report.get("semantic_note"):
            info=report.get("semantic_stats")
            st.caption(f"本机语义复核 · 覆盖 {info['covered']:,}/{info['total']:,} 个有效字符 · {len(report['semantic'])} 项待核"
                       if info else report["semantic_note"])
        if state not in ("skipped","interrupted","short") and report:
            st.page_link(pages["sources"], label="查看范围与来源 →", query_params=params)

    if state!="short":
        if scan_status(scan_key)=="running":
            st.caption("同稿已有任务运行中，请在检测记录中查看。")
        else:
            label = "补充查重" if state=="skipped" or not report else "重新查重"
            with st.expander(label,expanded=state in ("failed","interrupted")):
                selected = mode_picker(f"retry_mode_{vid}",mode)
                if st.button("开始"+label,key=f"scan_{vid}"):
                    try:
                        rid = start_scan(scan_key,data["rows"],field,previous_version,selected)
                    except ValueError as error:
                        st.error(str(error))
                    else:
                        st.switch_page(pages["project"],query_params={**params,"r":rid})
    if show_sources:
        fresh = report.get("fresh") or {}
        missing = sum(row["count"] for row in fresh.get("ranking", [])) - len(fresh.get("items", []))
        if missing > 0:
            st.warning(f"本稿另有 {missing:,} 条匹配已计入重复率，未保留逐条位置。可在「论文查重」中按来源补查。")
        matches = [item for item in findings(data,report) if item.source]
        if matches:
            requested = st.query_params.get("issue")
            initial = next((i for i,item in enumerate(matches) if item.key==requested),0)
            pick = st.selectbox("查看匹配来源",range(len(matches)),index=initial,
                         format_func=lambda k:f"{matches[k].location} · {matches[k].kind} · {matches[k].source}")
            item = matches[pick]
            reader("论文原文",marked(item.context,item.start,item.end),item.source,escape(item.evidence))
            source_advice(item)
            link = report.get("links",{}).get(item.source,"")
            if link.startswith(("https://","http://")):
                st.link_button("打开文献出处", link)
            st.page_link(pages["original"], label="定位到原文 →",
                         query_params={**params,"issue":item.key,"from":"sources"})
            st.page_link(pages["issues"], label="复核这条证据 →",query_params={**params,"issue":item.key})


def run_label(row):
    if not row["mode"]:
        return f"历史查重 · 记录 {row['id']}"
    if row["mode"]=="skip":
        return f"{row['created'].replace('T',' ')} · 未选择查重 · #{row['id']}"
    label = MODES.get(row["mode"],"历史查重")
    return f"{row['created'].replace('T',' ')} · {label} · {STATES[row['state']]} · #{row['id']}"


def local_summary(data,group,count):
    enabled = data["formatting" if group=="format" else "content"]
    if not enabled:
        return "未选择","本次跳过此项。"
    if "checked" not in data:
        return f"{count} 项","历史记录未保存检查范围。"
    allowed = set(CONTENT_RULES) if group=="content" else set(data["checked"]+data["skipped"])-set(CONTENT_RULES)
    checked = allowed.intersection(data["checked"])
    skipped = allowed.intersection(data["skipped"])
    if not count and not checked:
        return "未能检查","缺少可核对的内容或版式。"
    detail = f"核对了 {len(checked)} 类规则"
    if skipped:
        detail += f"，另有 {len(skipped)} 类缺少依据"
    return f"{count} 项",detail+"。"


def render_workbench(pages, view):
    if view == "validation":
        from validation_ui import render_benchmark
        st.header("查重实测与样例")
        render_benchmark()
        st.divider()
        st.subheader("中文规则与边界样例")
        st.write("用预先标注的中文示例检查数值、格式和文字匹配规则，可离线复算。")
        results = validation_cases()
        st.metric("符合预期的样例", f"{sum(r['结果']=='符合预期' for r in results)} / {len(results)}")
        st.dataframe(results, hide_index=True)
        st.caption("这些样例只验证所列规则。评估整篇论文还需更多独立标注的稿件。")
        return
    if view == "new":
        st.header("检查新论文")
        draft_form(pages, None)
        return
    with database() as db:
        record = db.execute("SELECT * FROM projects WHERE id=?", (st.query_params.get("p"),)).fetchone()
        if not record:
            st.info("这个论文项目不存在，请返回工作台选择。")
            return
        project = record["id"]
        versions = db.execute("SELECT id,num,digest,created FROM versions WHERE project=? ORDER BY num DESC",
                              (project,)).fetchall()
        by_id = {str(row["id"]):row for row in versions}
        if not versions:
            st.info("这个项目还没有稿件。")
            return
        raw_version = st.query_params.get("v", str(versions[0]["id"]))
        if raw_version not in by_id:
            st.warning("这个稿件版本不属于当前项目，或已被删除。")
            return
        version = by_id[raw_version]
        vid, num = version["id"], version["num"]
        params = {"p":project, "v":vid}
        def load(version_id):
            row = db.execute("SELECT payload FROM versions WHERE id=?", (version_id,)).fetchone()
            return read_version(row["payload"])
        data = load(vid)
        old_id = next((row["id"] for row in versions if row["num"] == num-1), None)
        old = load(old_id) if old_id is not None and view in ("issues","versions","edit","project") else None
        previous = latest(db,old_id) if old_id is not None and view == "issues" else {}
    scan_key = (database_path(), vid, (project, version["digest"], version["created"]))
    recover_interrupted(scan_key)
    with database() as db:
        runs = {r["id"]:r for r in scan_history(db,vid)}
        requested = st.query_params.get("r","")
        rid = next((i for i in runs if str(i)==requested),next(iter(runs),None))
        if requested and str(rid)!=requested:
            st.warning("该记录不属于当前稿件，请返回工作台重新选择。")
            return
        if rid:
            params["r"]=rid
        report = read_scan(db,vid,rid) if rid else {}
    with st.container(horizontal=True,key="project_nav"):
        for dest,label in (("project","检测报告"),("issues","逐条复核"),("edit","修改与批注"),
                           ("sources","查重来源"),("versions","两稿对照"),("revision","上传修改稿")):
            if view==dest or (view=="original" and dest=="issues"):
                st.html(f'<span class="tl-current" aria-current="page">{label}</span>')
            else:
                st.page_link(pages[dest],label=label,query_params=params,width="content")
    if view!="project":
        st.caption(f"第 {num} 稿 · "+plain_label(record["name"]))
    if view == "revision":
        st.header("上传修改稿",anchor=False)
        draft_form(pages, record, version_profile(data), {**data, "mode":report.get("mode")})
        return
    if view == "issues":
        chapter_report(vid, data, report, old_id, old, previous, num, pages, params)
        return
    if view == "edit":
        render_edit(pages,params,scan_key,record,num,data,report,old_id,old,vid==versions[0]["id"])
        return
    if view == "original":
        item = next((i for i in findings(data,report) if i.key==st.query_params.get("issue")), None)
        if item:
            st.header("原文定位")
            st.caption(item.location if item.cell else f"{item.section} · {item.location}")
            original_excerpt(data, item)
            if st.query_params.get("from") == "sources":
                st.page_link(pages["sources"],label="返回匹配来源",query_params={**params,"issue":item.key})
            else:
                group = st.query_params.get("group", "")
                back = {**params, "issue":item.key}
                if group in ("format","content"):
                    back["group"] = group
                st.page_link(pages["issues"],label="返回这条复核",query_params=back)
        else:
            st.info("当前检查结果中找不到这条记录。")
            st.page_link(pages["issues"],label="返回问题列表",query_params=params)
        return
    if view == "versions":
        version_comparison(pages, project, vid, old_id, old, data)
        return
    if view == "sources":
        st.header("论文查重")
        scan_panel(pages, params, scan_key, data, record["field"], old_id, report, show_sources=True)
        return
    with st.container(horizontal=True,vertical_alignment="center",horizontal_alignment="distribute",key="report_title"):
        st.header("论文检测报告",anchor=False,width="content")
        choice = st.selectbox("已保存版本", list(by_id),index=list(by_id).index(raw_version),
                              format_func=lambda v:f"第 {by_id[v]['num']} 稿",key=f"version_{project}_{vid}",
                              width=145,label_visibility="collapsed")
    st.write(plain_label(record["name"]))
    if choice != raw_version:
        st.switch_page(pages["project"],query_params={"p":project,"v":choice})
    st.caption(f'{record["field"]} · 第 {num} 稿 · {len(data["rows"])} 个正文段落 · {len(data["tables"])} 个表格')
    for note in data.get("read_notes", []):
        (st.warning if "读取提示" in note else st.caption)(note)
    if len(runs)>1:
        def choose_run():
            st.query_params["r"] = str(st.session_state[f"history_{vid}"])
        st.session_state[f"history_{vid}"] = rid
        selected = st.selectbox("检测记录",list(runs),
                                format_func=lambda i:run_label(runs[i]), key=f"history_{vid}",on_change=choose_run)
        if selected!=rid:
            st.switch_page(pages["project"],query_params={**params,"r":selected})
    elif rid:
        st.caption(run_label(runs[rid]))
    if old:
        revision_result(pages,params,old,data,num)
    format_count = len(data["format_indices"])
    with st.container(key="report_metrics"):
        content_col, format_col, similarity_col = st.columns(3)
    for column, title, count, group in ((content_col,"内容问题",len(data["issues"])-format_count,"content"),
                                        (format_col,"格式提示",format_count,"format")):
        with column:
            value, note = local_summary(data,group,count)
            st.metric(title,value)
            st.caption(note)
            if count:
                st.page_link(pages["issues"],label="查看"+title+" →",query_params={**params,"group":group})
    with similarity_col:
        scan_panel(pages, params, scan_key, data, record["field"], old_id, report)
    if data["content"]:
        evidence(data)
        ai_panel(scan_key,data)
        if data.get("chapter_ai",{}).get("count"):
            for item in findings(data,{}):
                if item.kind.startswith(("AI 跨章节 · ","AI 跨段 · ")):
                    st.page_link(pages["issues"],label=f"第 {item.line} 段 · {item.kind} →",
                                 query_params={**params,"group":"content","issue":item.key})
    with st.expander("检测依据与计算口径"):
        if data.get("checked"):
            st.write("已核对 · "+"、".join(data["checked"]))
        if data.get("skipped"):
            st.caption("未取得足够依据 · "+"、".join(data["skipped"]))
        if data["formatting"]:
            format_details(data)
        st.write("逐字重复率 = 已匹配的有效字符数 ÷ 稿件有效字符数。忽略标点、空白和英文大小写，连续匹配至少 13 个字符计入。同一处命中多篇只计一次，引文也计入。")
        st.page_link(pages["validation"], label="查看规则实测 →")
    for dest,label in (("issues","逐条复核"),("versions","与上一稿对照"),("edit","修改与复检")):
        st.page_link(pages[dest],label=label+" →",query_params=params)
    with st.expander("项目管理"):
        confirm=st.checkbox("确认删除此项目及全部版本",key=f"delete_check_{project}")
        if st.button("删除本机项目",disabled=not confirm,key=f"delete_{project}"):
            with database() as db: db.execute("DELETE FROM projects WHERE id=?",(project,))
            st.switch_page(pages["home"])


def format_details(data):
    profile = version_profile(data)
    st.write("格式标准 · "+standard_label(profile))
    render_template(profile)
    st.caption("通用检查包括标题层级、图表和引用编号。Word 文档还可检查同级标题的显式版式。")
    for note in data["format_notes"]:
        st.caption(note)
    if data.get("filetype") != "docx":
        st.caption("当前稿件为纯文本。字号、行距与页面设置需要 Word 文档才能读取。")


def version_comparison(pages, project, vid, old_id, old, data):
    if old:
        st.markdown("### 与上一稿对照")
        st.page_link(pages["issues"], label="打开上一稿复核记录", query_params={"p": project, "v":old_id})
        if (old["profile"],old["content"],old["formatting"])!=(data["profile"],data["content"],data["formatting"]):
            st.info("两稿的检查项目或标准不同，请分别查看原报告。未检查的项目不会标为已修正。")
            return
        st.caption("对照本地规则结果。AI 和查重请分别查看两稿报告，核对数据不同时不比较 CSV 提示。")
        diff=changes(*comparable(old,data))
        if diff:
            i=st.selectbox("复查记录",range(len(diff)),format_func=lambda j:f"{j+1} · {diff[j][0]} · {(diff[j][1] or diff[j][2])[:32]}")
            status,before,after,reason=diff[i]
            reader("上一稿",escape(before or "上版无此项"),"本稿 · "+status,escape(after or "未定位到对应段落"))
            st.caption("检查依据："+reason)
            item=sha256(json.dumps(diff[i],ensure_ascii=False).encode()).hexdigest()
            with database() as db:
                decision=db.execute("SELECT note FROM decisions WHERE version=? AND item=?",(vid,item)).fetchone()
            with st.form(f"confirm_{vid}_{item}"):
                note=st.text_input("作者复核记录",value=decision[0] if decision else "")
                if st.form_submit_button("保存复核记录"):
                    with database() as db:
                        db.execute("INSERT OR REPLACE INTO decisions VALUES(?,?,?)",(vid,item,note))
                    st.success("已保存作者记录。")
        else:
            st.caption("两稿均无规则校对发现。")
    else:
        st.info("上传第二稿后，可以在这里对照两稿。")
