from dataclasses import dataclass
import sqlite3

import streamlit as st

from format_profiles import CustomStandard, GENERAL, MARGINS, PROFILES, check_template
from manuscript_ui import choose
from proofreading import audit
from project_store import custom_standards, database, save_custom_standard


CHECKS = {
    "比例与通过率": "没有识别到可验算的比例算式、通过率或问卷回收率。",
    "数据一致性": "没有识别到跨章节同口径数据，或可以和表格比对的组别人数。",
    "标题层级": "没有识别到两个可比较的标题层级。",
    "图表编号": "没有识别到图表题注或编号引用。",
    "引用编号": "没有识别到可与参考文献表核对的引用编号。",
    "Word 标题版式": "没有识别到可比较的同级标题显式字号或行距。",
}


@dataclass(frozen=True)
class CheckItem:
    label: str
    status: str
    detail: str
    line: int = 0
    quote: str = ""


def check_paper(rows, tables, raw, filetype, profile, *, format_only=False):
    coverage = {}
    format_findings = set()
    findings = audit(rows, tables, coverage=coverage, format_findings=format_findings if format_only else None)
    checks = CHECKS
    if format_only:
        checks = {name: detail for name, detail in CHECKS.items() if name not in ("比例与通过率", "数据一致性")}
        findings = [item for item in findings if item in format_findings]
        coverage = {name: item for name, item in coverage.items() if name in checks}
    measured_items = set()
    template_findings, notes = check_template(profile, rows, raw, filetype, measured_items=measured_items)
    findings = sorted(findings + template_findings, key=lambda item: item[0])
    items = [
        CheckItem(f"第 {line} 段 · {quote[:23]}{'…' if len(quote) > 23 else ''}", status, detail, line, quote)
        for line, status, quote, detail in findings
    ]
    for name, evidence in coverage.items():
        if evidence is not None:
            line, quote, detail = evidence
            items.append(CheckItem(name, "已检查，未见异常", detail, line, quote))
    if "Word 标题版式" not in coverage:
        detail = ("请上传 Word 文档以读取标题字号和行距。" if filetype != "docx"
                  else CHECKS["Word 标题版式"])
        items.append(CheckItem("Word 标题版式", "未检查", detail))
    return {
        "items": items,
        "errors": sum(status == "确定错误" for _, status, _, _ in findings),
        "review": sum(status != "确定错误" for _, status, _, _ in findings),
        "checked": bool(coverage or measured_items),
        "notes": notes,
        "skipped": [message for name, message in checks.items()
                    if name not in coverage and name != "Word 标题版式"],
    }


def standard_label(profile):
    return f"自定义 · {profile.name}" if isinstance(profile, CustomStandard) else PROFILES[profile][0]


def render_template(profile):
    with st.expander("查看模板"):
        st.markdown("**论文标题**　→　**摘要与关键词**　→　**正文**　→　**参考文献**")
        st.caption("结构示意 · 正文章节可按研究方法、结果与讨论组织。")
        if isinstance(profile, CustomStandard):
            rules = profile.rule_labels()
            if rules:
                st.caption("本标准新增的自动检查")
                for rule in rules:
                    st.text(rule)
            else:
                st.caption("沿用通用检查规则。")
            if profile.manual:
                st.caption("人工核对要求")
                st.text(profile.manual)
        else:
            _, url, scope = PROFILES[profile]
            st.text(f"本标准可自动核对 · {scope}")
            if url:
                st.link_button("查看发布单位的完整格式规范", url)


def add_standard():
    with st.expander("添加自定义标准"):
        st.caption("按需填写规则，留空的项目沿用通用检查。标准保存后可在本机重复选用。")
        with st.form("proof_custom_standard"):
            name = st.text_input("标准名称", placeholder="例如：我的学校本科论文", max_chars=60)
            content, layout = st.tabs(("摘要与关键词", "Word 版式"))
            with content:
                st.caption("摘要字数按汉字、字母和数字计数，关键词按标点分隔计数。")
                cols = st.columns(2)
                abstract = tuple(col.number_input(f"摘要{bound}字数", min_value=0, max_value=20_000,
                                                  value=None, step=1, placeholder="留空不限")
                                 for col, bound in zip(cols, ("最少", "最多")))
                cols = st.columns(2)
                keywords = tuple(col.number_input(f"关键词{bound}数量", min_value=0, max_value=100,
                                                  value=None, step=1, placeholder="留空不限")
                                 for col, bound in zip(cols, ("最少", "最多")))
                no_refs = st.checkbox("摘要避免出现数字型文献标注")
            with layout:
                st.caption("Word 版式规则适用于可读的 .docx 文件。字号以磅为单位，页边距以厘米为单位。")
                sizes = tuple(col.number_input(f"{level} 级编号标题字号（磅）", min_value=1.0, max_value=100.0,
                                              value=None, step=.5, placeholder="留空不限")
                              for level, col in enumerate(st.columns(3), 1))
                margins = tuple(col.number_input(f"{side}页边距（厘米）", min_value=0.0, max_value=20.0,
                                                value=None, step=.01, placeholder="留空不限")
                                for col, (_, side) in zip(st.columns(4), MARGINS))
            manual = st.text_area("其他要求（人工核对，可选）", height=80, max_chars=2_000,
                                  placeholder="例如：封面须使用学院提供的模板")
            submit = st.form_submit_button("保存并使用", type="primary")
        if submit:
            try:
                standard = CustomStandard(name, abstract, keywords, no_refs, sizes, margins, manual)
                with database() as db:
                    key = save_custom_standard(db, standard)
                st.success("自定义标准已保存并选用。")
                return key, standard
            except ValueError as exc:
                st.error(str(exc))
            except (sqlite3.Error, OSError):
                st.error("暂时无法保存自定义标准，请稍后重试。")
    return None


def render_standard_picker(initial=GENERAL, *, key_name="proof_profile", compact=False):
    picker = st.container()
    options = {key: key for key in PROFILES}
    try:
        with database() as db:
            options.update(custom_standards(db))
    except (sqlite3.Error, OSError, ValueError, TypeError):
        st.warning("暂时无法读取自定义标准。仍可使用内置标准。")
    if isinstance(initial, CustomStandard):
        snapshot = initial
        initial = next((k for k,v in options.items() if v==snapshot), "previous-standard")
        options[initial] = snapshot
    if compact:
        with st.popover("查看模板或添加自定义标准",width="stretch"):
            preview = st.container()
            added = add_standard()
    else:
        added = add_standard()
    if added:
        key, standard = added
        options[key] = standard
        st.session_state[key_name] = key
    else:
        fallback = st.session_state.get("manuscript_profile", GENERAL) if key_name=="proof_profile" else initial
        if st.session_state.get(key_name) not in options:
            st.session_state[key_name] = fallback if fallback in options else GENERAL
    with picker:
        selected = st.selectbox("格式标准", list(options), format_func=lambda key: standard_label(options[key]),
                                key=key_name)
    if key_name=="proof_profile":
        st.session_state["manuscript_profile"] = selected
    profile = options[selected]
    if compact:
        with preview:
            render_template(profile)
    else:
        render_template(profile)
    return selected, profile


def show_format_results(report, profile):
    items = report["items"]
    errors, review = report["errors"], report["review"]
    st.caption(f"格式标准 · {standard_label(profile)}")
    if errors or review:
        st.caption(f"{errors} 项确定错误 · {review} 项待核实")
    elif report["checked"]:
        st.success("已完成的格式检查未发现问题。")
    else:
        st.info("暂未识别到可校对的格式项目。")

    def label(index):
        item = items[index]
        return f"{item.status} · {item.label}"

    if len(items) <= 8:
        selected = st.radio("定位校对结果", range(len(items)), format_func=label,
                            key="proof_item", label_visibility="collapsed")
    else:
        selected = choose(len(items), "定位校对结果", label, "proof_item")
    item = items[selected]
    with st.container(border=True):
        st.caption(item.status)
        st.text(item.detail)
    if report["notes"] or report["skipped"]:
        with st.expander("检查覆盖范围"):
            for note in report["notes"]:
                st.caption(note)
            for note in report["skipped"]:
                st.caption(f"未检查 · {note}")
    if isinstance(profile, CustomStandard) and profile.manual:
        with st.expander("人工核对要求"):
            st.text(profile.manual)
    return item


def render_proof():
    from manuscript_review import render_manuscript_review

    render_manuscript_review(format_first=True)


