"""Local, report-scoped correction of the bibliography used for text statistics."""
from bisect import bisect_right
import re

import streamlit as st

from paper_sections import body_stats
from plagiarism_skill import bibliography_range


def line_range(value, starts, length):
    if value == "0":
        return length, length
    match = re.fullmatch(r"(\d{1,6})\s*[-–至]\s*(\d{1,6})", value)
    if match:
        first, last = map(int, match.groups())
        if 1 <= first <= last <= len(starts):
            return starts[first-1], starts[last] if last < len(starts) else length
    raise ValueError(f"请填写第 1 至 {len(starts)} 行内的起止行号，例如 2-3。输入 0 可取消书目扣除。")


def review_bibliography(paper, sources, mask, token_k, extra):
    state = st.session_state
    auto = bibliography_range(paper)
    starts = [0] + [m.end() for m in re.finditer("\n", paper) if m.end() < len(paper)]
    with st.expander("核对或修正参考文献范围"):
        st.caption("按提取后的原文行号填写，含标题和末行。输入 0 不扣除书目，清空后应用可恢复自动识别。"
                   "修正只更新本报告的文字扣除、正文统计和片段提示，检索、语义和文献核查仍按提交时的范围。")
        with st.form("match_bib_edit", border=False):
            value = st.text_input("参考文献起止行", placeholder="例如 35-48", max_chars=24, key="match_bib_input")
            if st.form_submit_button("应用书目范围"):
                try:
                    state.match_bib_range = line_range(value.strip(), starts, len(paper)) if value.strip() else auto
                except ValueError as error:
                    st.error(str(error))
        current = state.get("match_bib_range", auto)
        a,b = current
        method = "自动识别" if current == auto else "手动修正"
        if a < b:
            first,last = bisect_right(starts,a),bisect_right(starts,b-1)
            note = f"{method}的参考文献范围为第 {first}–{last} 行（第 {a+1}–{b} 字）。"
            st.caption(note)
            with st.container(height=155):
                st.text(paper[a:b])
        else:
            note = "未自动识别到参考文献列表。" if current == auto else "已手动取消参考文献扣除。"
            st.caption(note)
        if st.checkbox("查看带行号的全文", key="match_bib_lines"):
            with st.container(height=260):
                st.text("\n".join(f"{i}  {s}" for i,s in enumerate(paper.split("\n"),1)))
    if current != auto and extra and "body" in extra:
        cached = state.get("match_bib_body")
        if not cached or cached[0] != current:
            body = body_stats(paper,sources,mask,token_k,extra.get("include_tail",False),current)
            state.match_bib_body = current, body
        extra = dict(extra,body=state.match_bib_body[1])
    return current,note,extra
