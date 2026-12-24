"""Writing and annotated Word downloads inside a manuscript project."""
from difflib import SequenceMatcher
from hashlib import sha256
from html import escape
from zipfile import BadZipFile
from xml.etree.ElementTree import ParseError

import streamlit as st

from author_review import findings, init_review, sync_reviews
from manuscript_revision import (comment_entries, edited_text, edits_for, original, rate_edit,
                                 recheck, revision_summary, save_edit)
from manuscript_ui import reader
from project_store import database
from scan_worker import start_scan
from word_revision import word_copy

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
DOC_ERRORS = (ValueError, BadZipFile, ParseError, KeyError, OSError, RuntimeError)


def _compare(before, after):
    left, right = [], []
    for tag,a,b,c,d in SequenceMatcher(None,before,after,autojunk=len(before)>1200).get_opcodes():
        x,y = escape(before[a:b]),escape(after[c:d])
        left.append(x if tag=="equal" or not x else "<del>"+x+"</del>")
        right.append(y if tag=="equal" or not y else "<mark>"+y+"</mark>")
    reader("原稿","".join(left),"修改后","".join(right))


def revision_result(pages,params,old,data,num):
    if any(old[k]!=data[k] for k in ("profile","content","formatting")):
        st.info("两稿采用的检查项目或标准不同，请分别查看报告。")
        return
    changed = ([i for i,(a,b) in enumerate(zip(old["rows"],data["rows"]),1) if a[0]!=b[0]]
               if data.get("revision_of") else [])
    remained,gone,added = revision_summary(old,data)
    st.markdown(f"#### 第 {num} 稿复检"+(f" · 修改了 {len(changed)} 段" if changed else ""))
    if data["content"] or data["formatting"]:
        st.write(f"仍检出 {remained} 项　·　原提示未再检出 {gone} 项　·　新提示 {added} 项")
        st.caption("按本地检查的问题类型和原文匹配。改写或缺少依据也可能让原提示消失，请逐项确认。AI 审查和查重单独查看。")
        if (old.get("research") or {}).get("provided") and (not old.get("source_digest") or old.get("source_digest")!=data.get("source_digest")):
            st.caption("未确认两稿使用相同的核对数据，已排除 CSV 提示。")
    if changed:
        with st.expander("逐段查看修改"):
            line = st.selectbox("修改位置",changed,format_func=lambda i:f"第 {i} 段 · {data['rows'][i-1][0][:38]}")
            _compare(old["rows"][line-1][0],data["rows"][line-1][0])
    st.page_link(pages["versions"],label="核对两稿的检查结果 →",query_params=params)


def _download(label, name, raw, rows, **kwargs):
    try:
        result = word_copy(raw,rows,**kwargs)
    except DOC_ERRORS as exc:
        st.warning("无法生成 Word 副本。"+str(exc))
        return
    st.download_button(label,result,name,DOCX,on_click="ignore")


def _annotations(vid,num,data,items,raw,old_id,old):
    st.caption(f"批注标在第 {num} 稿的原文上，包含检查依据、比对来源和已保存的作者备注。暂存修改需复检后再生成新批注。")
    if not items:
        st.info("本次已完成的检查没有可定位的批注。")
        return
    if not raw:
        st.caption("根据已提取的正文生成 Word，不包含原文件的图片、表格和版式。")
        if any(item.cell for item in items):
            st.warning("本稿没有 Word 原件，表格匹配仅供在线复核，不写入正文批注。")
            items = [item for item in items if not item.cell]
    else:
        st.caption("保留原有批注。遇到超链接等复杂内容，批注范围可能扩展到所在文字块。")
    prior = []
    if old and all(old[k]==data[k] for k in ("profile","content","formatting")):
        prior = findings(old,{})
    with database() as db:
        init_review(db)
        states = sync_reviews(db,vid,items,old_id,prior)
    include = st.checkbox("包含已核实的问题",key=f"verified_{vid}")
    entries = comment_entries(items,states,include)
    if not entries:
        st.caption("已全部核实，勾选上方选项可导出。")
        return
    start = 0
    if len(entries)>300:
        start = st.selectbox("分批导出",range(0,len(entries),300),
            format_func=lambda i:f"第 {i+1} 至 {min(i+300,len(entries))} 条")
    batch = entries[start:start+300]
    _download(f"下载带批注的原稿（{len(batch)} 条）",f"TruthLens-第{num}稿-批注{start+1}.docx",
              raw,data["rows"],entries=batch)


def render_edit(pages,params,key,record,num,data,report,old_id,old,is_latest):
    vid = key[1]
    with database() as db:
        raw = original(db,vid)
        edits = edits_for(db,vid)
    items = findings(data,report)
    cell_target = next((i for i in items if i.cell and i.key==st.query_params.get("issue")),None)
    if cell_target:
        st.caption(f"{cell_target.location} · 表格请下载批注稿，在 Word 中修改后上传复检。")
    st.header("修改与复检")
    st.caption(f"共 {len(data['rows'])} 段 · 已暂存 {len(edits)} 段修改")
    if report.get("state")=="running":
        st.info("查重仍在运行，当前批注只含已完成的检查。完成后刷新页面可加入查重结果。")
    with st.expander("Word 批注与原稿",expanded=bool(cell_target) or not is_latest or not raw and data["filetype"]=="docx",
                     on_change="rerun",key=f"word_{vid}") as panel:
        if panel.open:
            if raw:
                st.download_button("下载本稿 Word 原件",raw,f"TruthLens-第{num}稿.docx",DOCX,on_click="ignore")
            elif data["filetype"]!="docx":
                _download("下载本稿正文 Word",f"TruthLens-第{num}稿.docx",None,data["rows"])
            _annotations(vid,num,data,items,raw,old_id,old)
    if not is_latest:
        st.info("历史稿保留原有记录。请在最新稿上继续编辑。")
        st.page_link(pages["project"],label="打开最新稿 →",query_params={"p":params["p"]})
        return
    if data["filetype"]=="docx" and not raw:
        st.warning("这份历史稿没有保存 Word 原件。可下载正文批注版，或重新上传原 Word 文件后继续编辑。")
        st.page_link(pages["revision"],label="上传 Word 文件 →",query_params=params)
        return
    rows = data["rows"]
    if cell_target or not rows:
        st.page_link(pages["revision"],label="上传修改稿 →",query_params=params)
        if rows:
            st.page_link(pages["edit"],label="继续编辑正文 →",query_params=params)
        return
    by_line = {}
    for item in items:
        if not item.cell:
            by_line.setdefault(item.line,[]).append(item)
    requested = st.query_params.get("issue")
    target = next((item.line for item in items if item.key==requested),next(iter(by_line),1))
    pick = f"edit_line_{vid}"
    draft_key = f"unsaved_{vid}_{key[2][2]}"
    buffers = st.session_state.setdefault(draft_key,{})
    def jump(i):
        st.session_state[pick] = i
    if st.session_state.get(f"edit_target_{vid}")!=requested:
        st.session_state[f"edit_target_{vid}"] = requested
        st.session_state[pick] = target
    def label(i):
        count = len(by_line.get(i,[]))
        # Streamlit uses the displayed options to restore a selection after reruns.
        return f"第 {i} 段"+(f" · {count} 项提示" if count else "")+"　"+rows[i-1][0][:40]
    if pick not in st.session_state:
        st.session_state[pick] = next(iter(buffers),st.session_state.get("last_"+draft_key,target))
    line = st.selectbox("选择正文段落",range(1,len(rows)+1),format_func=label,key=pick)
    st.session_state["last_"+draft_key] = line
    if len(by_line)>1:
        prev_line = max((i for i in by_line if i<line),default=None)
        next_line = min((i for i in by_line if i>line),default=None)
        with st.container(horizontal=True,key="issue_steps"):
            st.button("← 上一问题段",disabled=prev_line is None,on_click=jump,args=(prev_line,))
            st.button("下一问题段 →",disabled=next_line is None,on_click=jump,args=(next_line,))
    matches = by_line.get(line,[])
    if matches:
        chosen = next((i for i,item in enumerate(matches) if item.key==requested),0)
        index = 0 if len(matches)==1 else st.selectbox("本段检查提示",range(len(matches)),index=chosen,
                             format_func=lambda i:f"{matches[i].kind} · {matches[i].quote[:42]}",
                             key=f"edit_issue_{vid}_{line}")
        item = matches[index]
        if not item.source and len(item.quote)+len(item.evidence)<180:
            st.html('<article class="tl-paper tl-edit-note"><header>'+escape(item.kind)+' · '+
                    escape(item.quote)+'</header><div>'+escape(item.evidence)+'</div></article>')
        else:
            reader("问题原文",escape(item.quote),item.source or item.kind,escape(item.evidence))
        st.page_link(pages["issues"],label="查看或填写复核备注 →",query_params={**params,"issue":item.key})
    before = rows[line-1][0]
    saved = edits.get(line,before)
    suggestion = rate_edit(rows,item,saved) if matches else None
    token = sha256((key[2][2]+saved).encode()).hexdigest()[:16]
    text_key = f"edit_text_{vid}_{line}_{token}"
    def remember():
        value = st.session_state[text_key]
        if value==saved:
            buffers.pop(line,None)
        else:
            buffers[line] = (saved,value)
    if text_key not in st.session_state:
        st.session_state[text_key] = buffers.get(line,(saved,saved))[1]
    current = st.text_area("修改正文",key=text_key,height=152,on_change=remember)
    other = next((i for i in buffers if i!=line),None)
    if other:
        st.warning("还有其他段落未保存，请先逐段保存再复检。")
        st.button(f"回到第 {other} 段",on_click=jump,args=(other,))
    if current!=saved:
        st.caption("本段未保存 · 本次会话内切换段落可保留，刷新或关闭网页前请保存。")
    elif line in edits:
        st.caption("本段已暂存 · 复检后将生成新稿。")
    else:
        st.caption("复检合并本段和已暂存的修改，保留原稿。")
    csv = (data.get("research") or {}).get("provided") or data.get("source_digest")
    with st.form(f"edit_{vid}_{line}_{token}",enter_to_submit=False):
        apply_rate = False
        if suggestion:
            apply_rate = st.form_submit_button(f"已核对原始数量，改为 {suggestion[0]} 并暂存")
        with st.container(horizontal=True):
            store = st.form_submit_button("保存本段")
            undo = st.form_submit_button("恢复本段原文",disabled=line not in edits)
        if csv:
            st.caption("本机未保存完整 CSV，请在复检时重新选择原核对数据。")
            source = st.file_uploader("原核对数据 CSV",type=["csv"],max_upload_size=1)
        local = data["content"] or data["formatting"]
        scan = st.checkbox("同时运行本机查重",value=not local or report.get("mode") in ("offline","fast","deep"),
                           disabled=not local)
        st.caption("沿用本稿的检查项目和格式标准。联网查重与 AI 跨章节审查可在新报告中单独启动。")
        submit = st.form_submit_button("保存并复检",type="primary",width="stretch",disabled=other is not None)
    if store or undo or submit or apply_rate:
        try:
            if apply_rate:
                if current!=saved:
                    raise ValueError("请先保存手动修改，再使用复算结果。")
                current = suggestion[1]
            with database() as db:
                save_edit(db,key,line,before if undo else current,buffers.get(line,(saved,None))[0])
                pending = edits_for(db,vid)
            buffers.pop(line,None)
            if submit:
                if not pending:
                    raise ValueError("请先修改正文再复检。")
                with st.spinner("正在复检修改稿…"),database() as db:
                    new,updated = recheck(db,key,pending,source.getvalue() if csv and source else b"")
                rid = start_scan(new,updated,record["field"],vid,"offline" if scan else "skip")
                st.switch_page(pages["project"],query_params={"p":params["p"],"v":new[1],"r":rid})
            st.toast("已恢复本段原文" if undo else "本段已保存")
            st.rerun()
        except DOC_ERRORS as exc:
            st.error(str(exc))
            with database() as db:
                edits = edits_for(db,vid)
    if line in edits:
        _compare(before,edits[line])
    if edits:
        with st.expander("核对并下载暂存修改稿",on_change="rerun",key=f"edited_{vid}") as draft:
            if draft.open:
                focus = st.selectbox("已修改段落",list(edits),format_func=label)
                _compare(rows[focus-1][0],edits[focus])
                _download("下载修改稿 Word",f"TruthLens-第{num}稿-修改中.docx",raw,rows,edits=edits)
                st.download_button("仅下载修改后正文",edited_text(data,edits).encode("utf-8-sig"),
                                   "TruthLens-修改中.txt","text/plain",on_click="ignore")
    st.page_link(pages["revision"],label="在 Word 中修改完了？上传修改稿 →",query_params=params)
