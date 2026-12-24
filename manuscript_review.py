
import os
import re
import traceback
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from html import escape
from xml.etree import ElementTree as ET
from zipfile import BadZipFile

import streamlit as st
import openai

from compare_inputs import CarriedFile
from manuscript_ui import choose
from numeric_check import check_pass_rates
from paper_upload import PAPER_TYPES, read_upload
from proofreading import audit, read_manuscript
from proofreading_ui import check_paper, render_standard_picker, show_format_results
from review import DocumentReview, MAX_ARTICLE_LENGTH, ReviewUnavailable, paragraphs, review_document


def safe_error_details(error, client=None):
    """Keep diagnostic details without printing credentials or request headers."""
    response = getattr(error, "response", None)
    request = getattr(error, "request", None)
    details = [
        f"Exception: {type(error).__name__}",
        f"HTTP status: {getattr(error, 'status_code', None)}",
        f"Request ID: {getattr(error, 'request_id', None)}",
        f"Code: {getattr(error, 'code', None)}",
        f"Type: {getattr(error, 'type', None)}",
        f"Parameter: {getattr(error, 'param', None)}",
        f"Message: {error}",
    ]
    if request is not None:
        url = request.url
        port = f":{url.port}" if url.port is not None else ""
        details.append(f"Request endpoint: {url.scheme}://{url.host}{port}{url.path}")
        details.append(f"Request method: {request.method}")
        details.append(f"Request body bytes: {request.headers.get('content-length', 'unknown')}")
        details.append(f"Request header bytes: {sum(len(k) + len(v) + 4 for k, v in request.headers.raw)}")
    key = getattr(client, "api_key", None)
    if isinstance(key, str):
        details.extend([
            f"Key character count: {len(key)}",
            f"Key has whitespace: {any(c.isspace() for c in key)}",
            f"Key has non-ASCII characters: {not key.isascii()}",
        ])
    details.append("Proxy environment configured: " + ", ".join(
        name for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")
        if os.getenv(name)
    ))
    if response is not None:
        details.append(f"Response HTTP version: {response.http_version}")
        for name in ("server", "content-type", "content-length", "x-request-id", "cf-ray", "via"):
            details.append(f"Response {name}: {response.headers.get(name)}")
        details.append(f"Response body:\n{response.text}")
    details.append("Traceback:\n" + "".join(traceback.format_exception(error)))
    text = "\n".join(details)
    secrets = [os.getenv("OPENAI_API_KEY"), getattr(client, "api_key", None)]
    if request is not None:
        authorization = request.headers.get("authorization", "")
        if authorization:
            secrets.extend([authorization, authorization.removeprefix("Bearer ")])
    for secret in sorted((s for s in secrets if s), key=len, reverse=True):
        text = text.replace(secret, "[REDACTED]")
    text = re.sub(r"sk-[A-Za-z0-9_-]+", "[REDACTED]", text)
    text = re.sub(r"(?i)(bearer\s+)[^\s\"'<>]+", r"\1[REDACTED]", text)
    text = re.sub(
        r"(?i)([\"']?(?:api[_-]?key|authorization)[\"']?\s*[:=]\s*[\"']?)[^\s\"',}\r\n]+",
        r"\1[REDACTED]",
        text,
    )
    return text


EXAMPLES = {
    "数字冲突": "阅读活动测试简报\n\n本周，学校对参加阅读活动的学生进行了测验。\n\n"
                "共有10人参加测试，其中8人通过，因此通过率为90%。\n\n活动组织方将根据这次测试结果调整后续练习。",
    "逻辑矛盾": "社区活动报名说明\n\n本次活动规定所有参与者必须年满18周岁，不设任何例外。\n\n"
                "报名结束后，小林今年16周岁，主办方确认他符合上述年龄规定，可以参加活动。",
    "正确文本": "阅读活动测试简报\n\n学校为参加阅读活动的学生安排了测验。\n\n"
                "共有10人参加测试，其中8人通过，因此通过率为80%。\n\n本简报汇总了这一次测验的结果。",
}


def load_example(name):
    st.session_state["article_input"] = EXAMPLES[name]
    previous = st.session_state.pop("manuscript_result", None)
    if previous and previous.task:
        previous.task.future.cancel()


def quote_label(start, end, spans):
    matches = [number for number, (left, right) in enumerate(spans, 1) if left < end and start < right]
    if not matches:
        return None
    return f"第 {matches[0]} 段" if len(matches) == 1 else f"第 {matches[0]} 至 {matches[-1]} 段"


def locate_quote(article, quote, spans):
    start = article.find(quote) if quote else -1
    if start < 0:
        return None
    end = start + len(quote)
    label = quote_label(start, end, spans)
    return (label, (start, end)) if label else None


def show_review(document, article):
    spans = paragraphs(article)
    located = []
    rejected = 0
    for issue in document.report.issues:
        primary = locate_quote(article, issue.quote.strip(), spans)
        if primary is None:
            rejected += 1
            continue
        related = [(quote, locate_quote(article, quote.strip(), spans)) for quote in dict.fromkeys(issue.related_quotes)
                   if quote.strip() != issue.quote.strip()]
        located.append((issue, primary, [(quote, match) for quote, match in related if match is not None]))

    with st.container(border=True, key="review_summary"):
        if document.complete:
            st.success("全文审查完成。")
        else:
            st.warning("本次审查部分完成，以下为已返回的发现。")
        summary_col, count_col = st.columns([3, 1])
        with summary_col:
            st.markdown("### 全文审查概览")
            if not rejected:
                st.text(document.report.summary)
            st.caption(f"正文共 {len(spans)} 段 · {len(article):,} 字符")
        count_col.metric("AI 疑似问题", len(located))
        if document.total_blocks > 1:
            st.caption(f"分段细查完成 {document.reviewed_blocks}/{document.total_blocks} 个区间")
        if not document.reviewed_whole:
            st.caption("全文关联检查未完成。")
        if document.skipped_paragraphs:
            locations = "、".join(f"第 {first} 段" if first == last else f"第 {first} 至 {last} 段"
                                  for first, last in document.skipped_paragraphs)
            st.caption(f"分段细查未完成的位置 · {locations}")
        if rejected:
            st.warning(f"{rejected} 项引用未能在原文中逐字匹配，已略过。")
        if not document.report.issues and document.complete:
            st.info("在本次审查范围内未发现明显逻辑问题。")

    if not located:
        return []

    def issue_label(index):
        issue, (label, _), _ = located[index]
        return f"{label} · {issue.category} · {issue.quote[:22]}"

    index = choose(len(located), "定位审查问题", issue_label, "article_issue")
    issue, (label, position), related = located[index]
    with st.container(border=True, key="article_evidence"):
        st.markdown(f"### {issue.category}")
        st.caption(f"原文位置 · {label}")
        st.text(issue.quote)
        for quote, (location, _) in related:
            st.caption(f"相关原文 · {location}")
            st.text(quote)
        st.markdown("**判断依据**")
        st.text(issue.explanation)
        st.markdown("**修改建议**")
        st.text(issue.suggestion)
    return [position, *(source[1] for _, source in related)]


def show_numbers(draft):
    from research_checks import evaluate
    checks = check_pass_rates(draft.article)
    verified_quotes = {check.quote for check in checks}
    spans = paragraphs(draft.article)
    format_findings = set()
    extra = [item for item in audit(draft.rows, draft.tables, format_findings=format_findings)
             if item not in format_findings and item[2] not in verified_quotes]
    added,scope=evaluate(draft.rows,draft.tables,draft.raw,draft.kind)
    extra.extend(added)
    with st.container(border=True, key="numeric_results"):
        st.markdown("### 本地数值核算")
        st.caption("从全文提取可识别的比例、回收率和可比数据。此步骤无需密钥。")
        if scope["counts"]:
            st.caption(" · ".join(f"{k} {n} 项" for k,n in scope["counts"].items()))
        for note in scope["notes"][:4]:
            st.caption(note)
        if not checks and not extra and not scope["counts"]:
            st.caption("全文暂未匹配到可自动验算的数字关系。")
        labels = {"match": "✅ 数值一致", "mismatch": "❌ 数值不一致", "invalid": "⚠️ 数据无法计算"}
        for check in checks:
            st.markdown(f"**{labels[check.status]}**")
            st.text(check.quote)
            if check.formula:
                st.code(check.formula, language="text")
            st.text(check.explanation)
        for line, status, quote, reason in extra:
            label = quote_label(*draft.format_positions[line - 1], spans)
            st.markdown(f"**{label or f'第 {line} 段'} · {status}**")
            st.text(quote)
            st.text(reason)


REVIEW_POOL = ThreadPoolExecutor(max_workers=3, thread_name_prefix="manuscript-review")


@dataclass(frozen=True)
class Draft:
    article: str
    rows: list
    tables: list
    raw: bytes
    kind: str
    name: str | None
    format_positions: list[tuple[int, int]]
    read_notes: tuple = ()


@dataclass(frozen=True)
class ContentOutcome:
    document: DocumentReview | None = None
    warning: str = ""
    error: str = ""
    details: str = ""


@dataclass
class ContentTask:
    future: Future
    progress: list[tuple[int, int]]


@dataclass
class ManuscriptResult:
    inputs: tuple
    draft: Draft
    numeric: bool = False
    content: ContentOutcome | None = None
    task: ContentTask | None = None
    format_result: tuple | None = None
    format_error: str = ""


def load_draft(upload, text):
    ordered = []
    notes = []
    rows, tables, raw, kind = read_manuscript(upload, text, preview=ordered, notes=notes)
    if kind == "docx":
        positions = []
        offset = 0
        for line, part in ordered:
            end = offset + len(part)
            if line is not None:
                positions.append((offset, end))
            offset = end + 2
        article = "\n\n".join(part for _, part in ordered)
    else:
        article = "\n".join(row[0] for row in rows) if notes else (read_upload(upload) if upload else text)
        positions = paragraphs(article)
    if len(article) > MAX_ARTICLE_LENGTH:
        raise ValueError(f"请提交不超过 {MAX_ARTICLE_LENGTH // 10_000} 万字符的文章。")
    return Draft(article, rows, tables, raw, kind, upload.name if upload else None, positions, tuple(notes))


def run_content(article, api_key, progress):
    client = None
    try:
        client = openai.OpenAI(api_key=api_key, timeout=90.0, max_retries=0)

        def update(done, total):
            progress[0] = (done, total)

        return ContentOutcome(document=review_document(client, article, on_progress=update))
    except ReviewUnavailable as error:
        return ContentOutcome(warning=str(error))
    except Exception as error:
        status = getattr(error, "status_code", None)
        message = f"API调用失败（HTTP {status}）" if status else "API调用失败"
        return ContentOutcome(error=message, details=safe_error_details(error, client))
    finally:
        if client is not None:
            client.close()


def start_content(run, api_key):
    if run.task is not None:
        return
    run.content = None
    run.numeric = True
    st.session_state.pop("article_issue", None)
    if len(api_key) < 20:
        run.content = ContentOutcome(error="请在左侧「连接设置」填写完整的 OpenAI API Key。")
    elif not api_key.isascii() or any(c.isspace() for c in api_key):
        run.content = ContentOutcome(error="API Key 中含有空白或非英文字符，请在左侧重新粘贴。")
    else:
        progress = [(0, 0)]
        run.task = ContentTask(REVIEW_POOL.submit(run_content, run.draft.article, api_key, progress), progress)


def collect_content(run):
    if run.task is None or not run.task.future.done():
        return False
    try:
        run.content = run.task.future.result()
    except Exception:
        run.content = ContentOutcome(error="内容审查未完成，请重试。")
    run.task = None
    return True


def show_original(article, positions, reveal):
    parts = []
    cursor = 0
    for start, end in sorted(set(positions)):
        if start < cursor:
            continue
        parts.extend((escape(article[cursor:start]), "<mark>", escape(article[start:end]), "</mark>"))
        cursor = end
    parts.append(escape(article[cursor:]))
    st.markdown("#### 原文预览")
    st.caption(f"{len(paragraphs(article))} 段正文")
    scroll = f"""<script>
    requestAnimationFrame(() => {{
      const source = document.querySelector('.tl-proof-source');
      if (!source) return;
      const mark = source.querySelector('mark');
      if (mark) source.scrollTop += mark.getBoundingClientRect().top
        - source.getBoundingClientRect().top - source.clientHeight * .3;
      if ({str(reveal).lower()}) {{
        source.closest('.st-key-proof_workspace')?.scrollIntoView({{block: 'start', behavior: 'instant'}});
      }}
    }});
    </script>""" if positions or reveal else ""
    original = "".join(parts)
    st.html(f'<div class="tl-proof-source" role="region" aria-label="稿件原文" tabindex="0">'
            f'<div>{original}</div></div>{scroll}', unsafe_allow_javascript=bool(scroll))


def format_position(draft, item):
    if not item.line:
        return []
    start, end = draft.format_positions[item.line - 1]
    match = draft.article.find(item.quote, start, end)
    return [(match, match + len(item.quote))] if match >= 0 else [(start, end)]


def show_content_results(run):
    positions = []
    if run.content:
        if run.content.document:
            positions = show_review(run.content.document, run.draft.article)
        if run.content.warning:
            st.warning(run.content.warning)
        if run.content.error:
            st.error(run.content.error)
            if run.content.details:
                with st.expander("查看错误详情（密钥已隐藏）", expanded=True):
                    st.code(run.content.details, language="text")
    if run.numeric:
        show_numbers(run.draft)
    elif run.task is None and run.content is None:
        st.info("勾选「内容审查」后即可检查前后矛盾、数字、论据和推理。")
    return positions


def show_results(run, profile_key):
    for note in run.draft.read_notes:
        (st.warning if "读取提示" in note else st.caption)(note)
    collect_content(run)

    @st.fragment(run_every=.8 if run.task is not None else None)
    def report():
        if collect_content(run):
            st.rerun()
        if run.task is not None:
            done, total = run.task.progress[0]
            detail = f" · 已返回 {done}/{total} 批结果" if total else ""
            st.info(f"AI 内容审查进行中{detail}")
        elif run.content and run.content.document:
            st.caption("内容审查已返回，可以切换查看。")
        preview, checks = st.columns([6, 5], gap="medium")
        positions = []
        with checks:
            content, formatting = st.tabs(("内容审查", "格式校对"), key="manuscript_result_view", on_change="rerun")
            if content.open:
                with content:
                    positions = show_content_results(run)
            if formatting.open:
                with formatting:
                    if run.format_error:
                        st.error(run.format_error)
                    elif run.format_result is None:
                        st.info("勾选「格式校对」并选择检查标准，即可核对稿件格式。")
                    else:
                        saved_key, profile, result = run.format_result
                        if profile_key is not None and saved_key != profile_key:
                            st.info("稿件或格式标准已变更，请重新校对。")
                        else:
                            positions = format_position(run.draft, show_format_results(result, profile))
        with preview:
            show_original(run.draft.article, positions, reveal=st.session_state.pop("reveal_manuscript_result", False))

    with st.container(key="proof_workspace"):
        heading, actions = st.columns([3, 2], vertical_alignment="center")
        heading.markdown("## 查看检查结果")
        if actions.button("用当前稿件去对照"):
            draft = run.draft
            handoff = ("", CarriedFile(draft.name, draft.raw)) if draft.name else (draft.article, None)
            st.session_state["compare_manuscript_handoff"] = handoff
            st.switch_page("views/compare.py")
        report()


def render_manuscript_review(*, format_first=False):
    st.title("稿件审查")
    st.caption("提交一次稿件，按需核对内容和格式。检查项对应同一份原文。")
    with st.container(border=True, key="editor_panel"):
        st.markdown("## 放入待审查的文章")
        paste, files = st.tabs(("粘贴全文", "上传文章"), key="article_mode", on_change="rerun")
        with paste:
            text = st.text_area("待审查文章", key="article_input", height=180,
                                placeholder="粘贴整篇文章，保留原有的标题和段落。", label_visibility="collapsed")
            with st.expander("查看审查示例"):
                for column, name in zip(st.columns(3), EXAMPLES):
                    column.button("数值一致" if name == "正确文本" else name, key="example_" + name,
                                  on_click=load_example, args=(name,), width="stretch")
        with files:
            upload = st.file_uploader("上传待审查文章", type=PAPER_TYPES, max_upload_size=32)
            st.caption("PDF 和扫描图片限 32 MB，其他文件限 8 MB。本机识别文字后再按所选项目审查。检查字号和行距请上传 Word。")
        upload, text = (upload, "") if files.open else (None, text)
        inputs = (upload.file_id if upload else None, text)

        content_col, format_col = st.columns(2)
        content = content_col.checkbox("内容审查", value=not format_first, key="manuscript_content")
        content_col.caption("前后矛盾、数字口径、论据和推理")
        formatting = format_col.checkbox("格式校对", value=format_first, key="manuscript_format")
        format_col.caption("标题、图表、引用及所选标准")
        profile_key, profile = render_standard_picker() if formatting else (None, None)
        if content:
            st.caption("内容审查会将稿件正文提交给已连接的 OpenAI 模型。格式校对和本地数值核算无需密钥。")
        action, number = st.columns([1, 1])
        submitted = action.button("开始检查", key="review_article", type="primary")
        numeric_only = number.button("仅校验数字", key="check_numbers")

    run = st.session_state.get("manuscript_result")
    if submitted or numeric_only:
        if submitted and not (content or formatting):
            st.warning("请先选择至少一项检查。")
        else:
            try:
                if run is None or run.inputs != inputs:
                    draft = load_draft(upload, text)
                    if run is not None and run.task is not None:
                        run.task.future.cancel()
                    run = ManuscriptResult(inputs, draft)
                    st.session_state["manuscript_result"] = run
                collect_content(run)
                if submitted and formatting:
                    run.format_result = None
                    run.format_error = ""
                    st.session_state.pop("proof_item", None)
                    draft = run.draft
                    if draft.rows:
                        try:
                            checked = check_paper(draft.rows, draft.tables, draft.raw, draft.kind, profile, format_only=True)
                            run.format_result = (profile_key, profile, checked)
                        except (BadZipFile, KeyError, ValueError, ET.ParseError, OSError) as error:
                            run.format_error = str(error) if type(error) is ValueError else "无法读取稿件的格式信息。"
                    else:
                        run.format_error = "这份文件没有可定位的普通段落，格式校对无法完成。"
                if submitted and content:
                    api_key = (st.session_state.get("connection_key") or os.getenv("OPENAI_API_KEY", "")).strip()
                    start_content(run, api_key)
                if numeric_only:
                    run.numeric = True
                st.session_state["manuscript_result_view"] = "格式校对" if submitted and formatting else "内容审查"
                st.session_state["reveal_manuscript_result"] = True
            except (BadZipFile, KeyError, ValueError, ET.ParseError, OSError) as error:
                st.warning(str(error) if type(error) is ValueError else "无法读取文章，请检查文件格式。")

    if run is not None:
        if run.inputs == inputs:
            show_results(run, profile_key)
        else:
            st.info("文章已修改，请重新检查以查看当前稿件的结果。")


