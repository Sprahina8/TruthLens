import sqlite3
from time import perf_counter
from paper_upload import PAPER_TYPES, read_upload
from library_center import add_saved_material, source_choices, save_panel
from zipfile import BadZipFile
from xml.etree import ElementTree as ET

import streamlit as st

from academic_db import PROVIDERS, SOURCE_DESCRIPTIONS, search_records
import chinese_fulltext
from concurrent.futures import ThreadPoolExecutor, as_completed
from integrity_review import review
from check_options import settings, optional_checks, investigate, local_pass, ONLY, COMBINED
from similarity_report import render_details
from match_session import (restore_draft, remember_draft, restrict_selection, draft_upload,
                           clear_report, clear_draft, snapshot, remember_report_view)
from report_evidence import review_panel
from discovery import FIELDS, discover_scope, read_group, supplement
from plagiarism_skill import auto_k, tokenize
from source_scope import Materials, candidate_groups, saved_scope, show_scope, scope_html
from paper_match import compare_passages
from local_semantic import ReferenceMemo


def show_empty_scope(notes,extra=None):
    st.info("本次未取得可比对文本。")
    st.caption("无法计算外部重复率，可更换检索词或选择个人文献后重试。")
    show_scope([], notes)
    report = ("<!doctype html><meta charset=utf-8><title>TruthLens 查重范围</title>"
              "<h1>本次未取得可比对文本</h1>" + scope_html([], notes) + review_panel(extra))
    st.download_button("下载查重范围说明", report.encode(), "TruthLens-查重范围.html", "text/html")


def academic_search():
    st.caption("可指定来源检索，再选择要比对的资料。维基文库、百科和教科书使用条目开头约 1200 个字符。")
    with st.form("academic_search"):
        providers = st.multiselect("检索来源", PROVIDERS, default=[chinese_fulltext.PROVIDER,"中文期刊公开摘要",
                                 "ChinaXiv","高校机构库（OpenAlex）","Crossref","DataCite"])
        query = st.text_input("论文题名或关键词", max_chars=300,
                              help="检索词仅发送到选中的数据库。ChinaXiv 可输入编号、DOI 或原文链接。")
        search = st.form_submit_button("检索文献")
    if providers:
        st.caption(" · ".join(f"{name}（{SOURCE_DESCRIPTIONS[name]}）" for name in providers))
    if search:
        st.session_state.pop("academic_selection", None)
        st.session_state.get("match_draft", {}).pop("academic_selection", None)
        search_notes = []
        records = []
        if query.strip() and providers:
            with st.spinner("正在检索所选数据库…"), ThreadPoolExecutor(max_workers=4) as pool:
                jobs = {pool.submit(search_records, db, query.strip()): db for db in providers}
                for job in as_completed(jobs):
                    db = jobs[job]
                    try:
                        results = job.result()
                        search_notes.append(f"{db} · 返回 {len(results)} 条候选 · 查询：{query.strip()}")
                        records.extend(results)
                    except (ValueError, KeyError, ET.ParseError, OSError):
                        search_notes.append(f"{db}：检索失败")
                        st.warning(f"{db} 检索失败，可单独重试该来源。")
        else:
            st.info("请输入检索词并选择至少一个来源。")
        records.sort(key=lambda record: PROVIDERS.index(record.provider))
        grouped = candidate_groups(records)
        st.session_state.academic_groups = {group[0].label: group for group in grouped}
        st.session_state.academic_records = {group[0].label: group[0] for group in grouped}
        st.session_state.academic_search_notes = sorted(search_notes)
        st.session_state.academic_total = len(records)
        if providers and query.strip() and not records:
            st.info("本次未取得可比对的文献，可更换来源或关键词。")
    if found := st.session_state.get("academic_records"):
        total = st.session_state.get("academic_total", len(found))
        st.caption(f"找到 {total} 条记录，合并后可选择 {len(found)} 篇。优先读取全文，读取失败时尝试其他同源记录。")
        if total > len(found):
            with st.popover("查看合并的来源"):
                rows = []
                for group in st.session_state.academic_groups.values():
                    if len(group) < 2:
                        continue
                    for i, item in enumerate(group):
                        rows.append({"论文":group[0].title, "顺序":"首选" if i == 0 else "备选",
                                     "来源":item.provider, "范围":item.kind, "标识":item.doi or item.identifier,
                                     "链接":item.url if item.url.startswith(("https://","http://")) else ""})
                st.dataframe(rows, hide_index=True,
                             column_config={"链接":st.column_config.LinkColumn(display_text="原文")})


def stage_progress(slot, label, size=None, *, started=None):
    """Throttle updates on the UI thread. Only count completed work."""
    last = 0.0
    def update(done, total=size):
        nonlocal last
        now = perf_counter()
        if total and (not done or done == total or now-last >= .18):
            elapsed = f" · 已用 {now-started:.1f} 秒" if started is not None else ""
            slot.progress(done/total,text=f"{label} · {done:,} / {total:,}"+elapsed)
            last = now
    if size:
        update(0)
    return update


def run_checks(paper,sources,mask,token_k,options,progress,started,times):
    """Commit each completed stage before optional checks can interrupt the run."""
    state=st.session_state
    common=[]
    tick=perf_counter()
    try:
        state.integrity_notes=review(paper,sources,common=common,
            progress=stage_progress(progress,"正在复核措辞",len(sources),started=started))
        wording_failed=False
    except (MemoryError,RuntimeError,ValueError,OverflowError,OSError):
        common.clear()
        state.integrity_notes=([],[])
        wording_failed=True
    times["措辞复核"]=perf_counter()-tick
    progress.empty()
    tick=perf_counter()
    try:
        extra=investigate(paper,sources,mask,token_k,options)
    except (MemoryError,RuntimeError,ValueError,OverflowError,OSError):
        extra=state.paper_extra
    times["正文统计与附加检查"]=perf_counter()-tick
    extra.setdefault("common",[]).extend(common)
    if wording_failed:
        extra.setdefault("incomplete",[]).append("措辞复核")
        extra["notes"].append("措辞复核未完成，未据此判断有无相似措辞。")
    state.paper_extra=extra


def render_paper_check():
    restore_draft()
    st.title("论文查重")
    st.caption("提交论文即可自动检索。深度查重可复核改写和翻译。三种模式都可勾选「仅用本机资料查重」离线检测。")
    editor = st.container(key="editor_panel")
    with editor:
        mode,deep,custom=settings()
    picker, status = editor.columns([1, 2], vertical_alignment="center")
    with picker.popover("选择论文类型", width="stretch"):
        fields = list(FIELDS)
        prior = st.session_state.get("paper_subject")
        if prior and prior not in fields:
            fields.append(prior)
        field = st.selectbox("选择学科，或输入自定义类型后按回车", fields,
                             accept_new_options=True, key="paper_subject",
                             help="例如：教育学、数字媒体艺术。自定义类型会用于联网检索。")
    status.text(f"当前类型：{field}")
    with editor.expander(f"手动检索文库和知识库（{len(PROVIDERS)} 个来源）"):
        academic_search()
    candidates = st.session_state.get("academic_records", {})
    choices=source_choices()
    restrict_selection("personal_selection", choices)
    restrict_selection("academic_selection", candidates)
    with editor.container(border=False):
        paper_text = st.text_area("待查论文", placeholder="粘贴论文正文，或上传文件后直接开始查重。", height=180, key="match_text")
        if paper_text:
            st.caption(f"已输入 {len(paper_text):,} / 200,000 字符 · 有效字符 {sum(c.isalnum() for c in paper_text):,}")
            if len(paper_text)>200000:
                st.warning("正文超过 20 万字符，请缩短后再提交。系统不会自动截断论文。")
        paper_file = draft_upload("上传论文", "paper_file", PAPER_TYPES)
        input_notice = st.empty()
        st.caption("PDF 最多 200 页，PDF 和扫描图片每份限 32 MB，其他文件限 8 MB。扫描页在本机识别，联网检索或 AI 复核仍按所选设置使用提取的文字。")
        st.caption("Word 读取正文、模板控件和表格文字，不跨单元格。内嵌图片请另存为扫描件。")
        with st.expander("自备参考资料（可选）"):
            source_text = st.text_area("参考资料", height=100, key="match_reference_text")
            files = draft_upload("上传参考资料", "match_files", PAPER_TYPES, multiple=True)
        personal = st.multiselect("从个人文献库加入",list(choices),max_selections=10,
                                  key="personal_selection") if choices else []
        if choices:
            st.caption("个人库只保存提取的文字。旧 Word 资料如含模板控件或多段表格，建议在上方重新上传原件。")
        selected = []
        if candidates:
            selected = st.multiselect("加入本次查重的资料", list(candidates),
                key="academic_selection", max_selections=5)
        rule = st.radio("匹配方式", ["逐字匹配", "中英文词元匹配"], horizontal=True, key="match_rule",
                        help="逐字匹配要求连续 13 个有效字符相同。词元匹配按中文单字、英文整词切分，中文等东亚文字占词元 30% 及以上时要求连续 13 个词元，否则为 6 个。两种重复率都按有效字符计。")
        options=optional_checks(mode,deep,custom)
        extended=options["extended"]
        remember_draft()
        current = snapshot(field,rule,paper_text,source_text,paper_file,files,personal,selected,options)
        online = []
        if not options["offline"]:
            if options["scope"] == COMBINED or (options["scope"] != ONLY and not (personal or selected or files or source_text.strip())):
                online.append("学科和检索词")
            if extended or options["deep"]:
                online.append("参考条目和正文关键词")
            if selected:
                online.append("选中文献的读取请求")
            if options["verify"]:
                online.append("参考文献核验信息")
            if options["ai"]:
                online.append("送交在线模型的正文和来源片段")
        st.caption("本次查重可能联网发送 " + "、".join(online) if online else "本次查重仅在本机进行。")
        submitted = st.button("开始论文查重", type="primary", key="match_submit")
        st.button("清空查重草稿和当前报告", key="match_clear", on_click=clear_draft,
                  help="同时清除本次会话的来源向量缓存。保留离线开关和已归档报告。")
    if submitted:
        started = perf_counter()
        progress = st.empty()
        preliminary = st.empty()
        clear_report()
        try:
            if options["offline"] and selected:
                raise ValueError("仅用本机资料时请取消手动检索候选，可先将文献保存到个人库后选择。")
            if paper_file and paper_text.strip():
                input_notice.error("待查论文请选择粘贴或上传其中一种。")
                return
            if not paper_file and not paper_text.strip():
                input_notice.error("请上传论文或粘贴正文。")
                return
            if len(files) > 20:
                raise ValueError("每次最多上传 20 份参考资料。")
            cells = []
            read_notes = []
            with st.spinner("正在读取正文，扫描页将逐页识别…"):
                paper = read_upload(paper_file,cells=cells,notes=read_notes) if paper_file else paper_text
            if len(paper) > 200000 or sum(c.isalnum() for c in paper) < 13:
                input_notice.error("请提供至少 13 个有效字符、总长不超过 20 万字符的论文正文。")
                return
            token_k = 0
            if rule == "中英文词元匹配":
                tokens = tokenize(paper)[0]
                token_k = auto_k(tokens)
                if len(tokens) < token_k:
                    raise ValueError(f"当前正文不足 {token_k} 个词元，请补充正文或切换为逐字匹配。")
            specified = bool(personal or selected or files or source_text.strip())
            times={"读取与校验":perf_counter()-started}
            if options["local"]:
                memo=st.session_state.setdefault("match_reference_memo",ReferenceMemo())
                options["semantic_cache"]={"reference_memo":memo,
                    "on_draft":stage_progress(progress,"正在分析正文片段",started=started)}
            if options["scope"]==ONLY and not specified:
                raise ValueError("请选择或上传指定资料，或改用自动检索。")
            auto = options["scope"]==COMBINED or not specified
            materials = Materials()
            scope = ("本机自动检索" if options["offline"] else "本机及联网自动检索") if auto else ONLY
            if auto and specified:
                scope += " + 指定资料"
            if not auto and (extended or options["deep"]):
                scope += " + 补充检索"
            materials.notes.append("查重范围 · "+scope)
            materials.notes.extend(read_notes)
            if specified:
                for label in personal:
                    try:
                        add_saved_material(materials,label,choices[label])
                    except (ValueError,OSError,KeyError,sqlite3.Error):
                        materials.notes.append(f"已跳过指定资料「{label}」，请检查本机文献库。")
                if selected:
                    materials.notes.extend(st.session_state.get("academic_search_notes", []))
                if source_text.strip():
                    try:
                        materials.add_custom("粘贴的参考资料",source_text)
                    except ValueError as error:
                        materials.notes.append(f"已跳过指定资料 · 粘贴的参考资料：{error}。")
                for file in files:
                    try:
                        reference_notes = []
                        materials.add_custom(file.name,read_upload(file,notes=reference_notes))
                        materials.notes.extend(f"参考资料 · {file.name} · {n}" for n in reference_notes)
                    except (ValueError, KeyError, BadZipFile, ET.ParseError, OSError, RuntimeError) as error:
                        reason = str(error) if type(error) is ValueError else "文件无法读取"
                        materials.notes.append(f"已跳过指定资料 · {file.name}：{reason}。")
                for uid in selected:
                    record = candidates[uid]
                    with st.spinner(f"正在读取 {record.provider} 文献…"):
                        try:
                            group = st.session_state.get("academic_groups", {}).get(uid, [record])
                            materials.add_record(*read_group(group, materials.notes))
                        except ValueError:
                            continue
            if not auto:
                if extended or options["deep"]:
                    with st.spinner("正在补充检索参考文献和正文关键词…"):
                        supplement(materials, paper, chapters=options["deep"])
                sources, links, notes, coverage = materials.unpack()
            else:
                with st.spinner("正在检索本机中文全文与摘要…" if options["offline"] else "正在按学科检索文库和知识库，读取候选资料…",show_time=True):
                    try:
                        sources, links, notes, coverage = discover_scope(
                            paper,field,extended=extended,deep=options["deep"],local_only=options["offline"],
                            local_semantics=options["local"],cross=options["cross"],include_tail=options["include"],
                            materials=materials,semantic_cache=options.setdefault("semantic_cache",{}),
                            progress=stage_progress(progress,"已完成检索的文库",started=started))
                    except (ValueError,OSError,KeyError,ET.ParseError):
                        materials.notes.append("自动检索失败，已保留可用资料。")
                        sources, links, notes, coverage = materials.unpack()
            st.session_state.match_submitted = current
            if not sources:
                st.session_state.paper_extra = investigate(paper,[],None,token_k,options)
                st.session_state.paper_empty_scope = notes
                show_empty_scope(notes,st.session_state.paper_extra)
                return
            tick=perf_counter()
            times["检索与读取来源"]=tick-started-times["读取与校验"]
            report, mask, counts = compare_passages(paper, sources, detailed=True, by_token=bool(token_k),
                fixed_k=token_k,progress=stage_progress(progress,"已比对资料",len(sources),started=started))
            times["文字比对"]=perf_counter()-tick
            st.session_state.match_times=times
            st.session_state.paper_extra=dict(mode=mode,semantic=[],references=[],internal=(0,[]),
                incomplete=["附加检查"],notes=["附加检查未完成，仅保留已完成的检测结果。"])
            st.session_state.paper_token_k = token_k
            st.session_state.report_details = (mask, counts)
            st.session_state.paper_cells = cells
            st.session_state.paper_source_links = links
            st.session_state.discovery_notes = notes
            st.session_state.paper_coverage = coverage
            st.session_state.paper_report = (paper,sources,report)
            preliminary.info(f"文字比对已完成 · 重合 {report[0]:,} / {report[1]:,} 字（{report[0]/report[1]:.2%}）。正在复核，稍后可查看完整报告。")
            run_checks(paper,sources,mask,token_k,options,progress,started,times)
            st.session_state.match_run = (mode,field,rule,perf_counter()-started)
        except MemoryError:
            st.session_state.pop("match_reference_memo",None)
            st.error("可用内存不足，检测未全部完成。请关闭暂时不用的程序后重试，或选用快速查重。")
        except (ValueError, KeyError, BadZipFile, ET.ParseError, RuntimeError, OSError) as error:
            st.error(str(error) if type(error) is ValueError else "文件读取失败，请检查格式或直接粘贴正文。")
        finally:
            progress.empty()
            preliminary.empty()
    if ("paper_report" in st.session_state or "paper_empty_scope" in st.session_state) and st.session_state.get("match_submitted") != current:
        st.info("稿件、资料或查重设置已更改。下方仍是上次提交的结果，请点击「开始论文查重」更新。")
    if "paper_empty_scope" in st.session_state:
        show_empty_scope(st.session_state.paper_empty_scope,st.session_state.get("paper_extra"))
    if "paper_report" in st.session_state:
        paper, sources, (hits,total,findings) = st.session_state.paper_report
        token_k = st.session_state.get("paper_token_k", 0)
        coverage = saved_scope(sources,st.session_state.get("paper_source_links"),st.session_state.get("paper_coverage"))
        st.metric("本次资料范围内的文字重复率", f"{100*hits/total:.2f}%")
        extra=st.session_state.get("paper_extra",{})
        pending=extra.get("incomplete",[])
        if ("本地语义复核" in pending and not extra["semantic"]
                and st.session_state.get("match_submitted")==current):
            retry=st.empty()
            if retry.button("仅重试本地语义复核",key="match_retry_local",
                            help="沿用本次来源，只运行本机模型。不会重新联网、清空试改或重算文字重复率。"):
                tick=perf_counter()
                options["semantic_cache"]={"reference_memo":st.session_state.setdefault("match_reference_memo",ReferenceMemo())}
                if local_pass(paper,sources,options,extra):
                    retry.success("本地语义复核已完成，文字比对与复核标记已保留。")
                st.session_state.setdefault("match_times",{})["最近一次语义重试"]=perf_counter()-tick
        if pending:
            st.warning("已保留文字比对结果。未完成的检查包括"+"、".join(pending)+"，请勿将缺失结果视为通过。")
        semantic = st.session_state.get("paper_extra",{}).get("semantic",[])
        if semantic:
            conflicts = sum(r["label"]=="表述冲突待核" for r in semantic)
            st.info(f"另有 {len(semantic)-conflicts} 条语义相似线索、{conflicts} 条表述冲突待核。"
                    "请在下方「重复片段与修改建议」核对原文和出处，以上线索不计入文字重复率。")
        if run := st.session_state.get("match_run"):
            prior_mode,prior_field,prior_rule,elapsed = run
            st.caption(f"{prior_mode} · {prior_rule} · 命中 {sum(n>0 for n in st.session_state.report_details[1])} / {len(sources)} 份资料 · 检测用时 {elapsed:.2f} 秒")
        if timings:=st.session_state.get("match_times"):
            with st.expander("查看各阶段用时"):
                for name,duration in timings.items():
                    st.caption(f"{name} · {duration:.2f} 秒")
                if "首次生成报告" not in timings:
                    reporting=st.empty()
                if stats:=st.session_state.paper_extra.get("semantic_stats"):
                    st.caption(f'正文 {stats["segments"]:,} 段 · 来源 {stats["references"]:,} 段 · 复用 {stats.get("reused",0):,} 段来源向量。')
        show_scope(coverage, st.session_state.get("discovery_notes", []))
        page_ranges = [r for r in st.session_state.get("paper_cells", []) if r[2].startswith("PDF 第")]
        if page_ranges:
            with st.expander("逐页核对 PDF 识别结果"):
                a,b,_ = st.selectbox("选择原文页", page_ranges, format_func=lambda r: r[2])
                st.text(paper[a:b])
        st.caption(f"上次提交的结果 · 比对 {len(sources)} 份资料 · {total} 个有效字符中有 {hits} 个命中，重叠位置只计一次。修改后请重新查重。")
        if "report_details" in st.session_state:
            begin=perf_counter()
            html,summary=render_details(paper,sources,(hits,total,findings),*st.session_state.report_details,
                           st.session_state.get("discovery_notes",[]),st.session_state.get("paper_source_links",{}),
                           st.session_state.get("integrity_notes", ([], [])), coverage, token_k=token_k, extra=st.session_state.get("paper_extra"),
                           cells=st.session_state.get("paper_cells",[]))
            if timings and "首次生成报告" not in timings:
                timings["首次生成报告"]=perf_counter()-begin
                reporting.caption(f'首次生成报告 · {timings["首次生成报告"]:.2f} 秒')
            save_panel(paper,html,summary,sources)
            remember_report_view()
        if not hits and not semantic and not st.session_state.paper_extra.get("incomplete") and not st.session_state.paper_extra.get("common") and not st.session_state.paper_extra.get("semantic_stats",{}).get("common"):
            st.info("本次参考资料中未找到达到阈值的连续相同片段。")
