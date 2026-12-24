
import os
import re
import traceback
from pathlib import Path

import streamlit as st
from openai import OpenAI

from review import ReviewReport, ReviewUnavailable, review_article
from numeric_check import EXAMPLE, SCOPE, check_pass_rates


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


st.set_page_config(
    page_title="TruthLens · 真理镜头", page_icon="🔎", layout="wide",
    initial_sidebar_state="collapsed",
)
st.html("<style>" + Path(__file__).with_name("ui.css").read_text(encoding="utf-8") + "</style>")

EXAMPLES = {
    "数字冲突": "共有10人参加测试，其中8人通过，因此通过率为90%。",
    "逻辑矛盾": "本次活动规定所有参与者必须年满18周岁，不设任何例外。小林今年16周岁，主办方确认他符合上述年龄规定，可以参加活动。",
    "正确文本": "共有10人参加测试，其中8人通过，因此通过率为80%。",
}


def load_example(name):
    st.session_state["article_input"] = EXAMPLES[name]
    st.session_state.pop("review_result", None)
    st.session_state.pop("numeric_article", None)


with st.sidebar:
    st.subheader("连接设置")
    st.caption("AI 审查需要连接 OpenAI。本地数值校验可直接使用。")
    entered_key = st.text_input(
        "OpenAI API Key", type="password",
        help="仅供当前页面会话使用，不写入代码或文件；留空时使用启动环境中的密钥。",
    )
    st.caption("密钥只用于连接 OpenAI，请勿发送到聊天或录屏中。")
    st.divider()
    st.markdown("**审查范围**")
    st.caption("文章内部的逻辑与表达，以及支持句式中的通过率。尚未接入外部事实检索。")

api_key = (entered_key or os.getenv("OPENAI_API_KEY", "")).strip()

st.html("""
<div class="tl-topbar"><div class="tl-brand"><span class="tl-logo">◎</span> TruthLens <span class="tl-brand-cn">真理镜头</span></div><span class="tl-top-note">文章逻辑审查工作台</span></div>
<div class="tl-hero"><div><div class="tl-eyebrow">READ CLOSELY. THINK CLEARLY.</div><h1>让每一处推理，<br>都有据可查<span class="tl-dot">。</span></h1><p>发现文章中的逻辑矛盾、数字冲突与推理漏洞。<br>从原文出发，给出解释与修改建议。</p></div><div class="tl-capabilities"><div class="tl-capability"><span class="tl-cap-icon">✦</span><div><strong>AI 逻辑审查</strong><small>引用原文 · 解释原因 · 提出建议</small></div></div><div class="tl-capability"><span class="tl-cap-icon tl-mint">＝</span><div><strong>独立数值校验</strong><small>本地计算 · 展示算式 · 无需密钥</small></div></div></div></div>
""")

editor, results = st.columns([1, 1.14], gap="large")
with editor:
    with st.container(border=True, key="editor_panel"):
        st.html('<div class="tl-section"><span class="tl-step">01</span><h2>放入待审查的文章</h2></div>')
        st.caption("从一个示例开始，或直接粘贴你的文章。")
        samples = st.columns(3)
        for column, name in zip(samples, EXAMPLES):
            column.button(name, key="example_" + name, on_click=load_example, args=(name,), width="stretch")
        article = st.text_area(
            "待审查文章", key="article_input", height=230,
            placeholder="粘贴报告、新闻或论述段落，检查其中的推理和数字关系……",
            label_visibility="collapsed",
        )
        st.caption(f"{len(article.strip()):,} 字符 · 修改文章后请重新审查")
        submit_col, number_col = st.columns([1, 1.12])
        submit = submit_col.button("开始智能审查", key="review_article", type="primary", width="stretch")
        numeric_submit = number_col.button("仅校验数字", key="check_numbers", width="stretch")
        st.caption("AI 审查需在左侧连接设置中填写密钥；数值校验无需密钥。")
        with st.expander("数值校验支持哪些句式？"):
            st.text(SCOPE)
            st.text("示例：" + EXAMPLE)
    st.html('<div class="tl-reading-tip"><strong>使用小提示</strong><p>先核对原文引用，再阅读解释与建议。AI 结果仅供辅助判断，最终修改由你决定。</p></div>')

with results:
    st.html('<div class="tl-section tl-result-heading"><span class="tl-step">02</span><h2>查看审查结果</h2><span class="tl-live-label">基于当前文章</span></div>')
    if submit:
        st.session_state.pop("review_result", None)
        st.session_state.pop("numeric_article", None)
        if article.strip():
            st.session_state["numeric_article"] = article
        if not article.strip():
            st.warning("请先输入需要分析的文章！")
        elif len(api_key) < 20:
            st.error("API Key 缺失或不完整，请在左侧填写完整的 OpenAI API Key 后重试。")
        elif not api_key.isascii() or any(c.isspace() for c in api_key):
            st.error("API Key 中含有空白或非英文字符，请在左侧重新粘贴完整密钥。")
        else:
            with st.spinner("正在阅读文章，查找逻辑与数字问题……"):
                client = None
                try:
                    client = OpenAI(api_key=api_key)
                    report = review_article(client, article)
                    st.session_state["review_result"] = {"article": article, "report": report.model_dump()}
                except ReviewUnavailable as e:
                    st.warning(str(e))
                except Exception as e:
                    status = getattr(e, "status_code", None)
                    st.error(f"API调用失败（HTTP {status}）" if status else "API调用失败")
                    with st.expander("查看错误详情（密钥已隐藏）", expanded=True):
                        st.code(safe_error_details(e, client), language="text")

    if numeric_submit:
        st.session_state.pop("numeric_article", None)
        if article.strip():
            st.session_state["numeric_article"] = article
        else:
            st.warning("请先输入需要校验的文章！")

    saved_result = st.session_state.get("review_result")
    numeric_article = st.session_state.get("numeric_article")
    valid_review = saved_result is not None and saved_result["article"] == article
    valid_numeric = numeric_article is not None and numeric_article == article
    stale = (saved_result is not None and not valid_review) or (numeric_article is not None and not valid_numeric)
    if stale:
        st.info("文章已修改，请重新审查或校验数字，查看当前文章的结果。")

    if valid_review:
        report = ReviewReport.model_validate(saved_result["report"])
        with st.container(border=True, key="review_summary"):
            st.success("智能审查完成！")
            summary_col, count_col = st.columns([3, 1])
            with summary_col:
                st.markdown("### AI 审查结论")
                st.text(report.summary)
            count_col.metric("AI 疑似问题", len(report.issues))
            st.caption("仅审查文章中的逻辑与表达，未核验外部事实，请结合原文人工复核。")
            if not report.issues:
                st.info("AI 未发现明显逻辑问题。请同时查看独立数值校验；这不代表文章中的所有事实均已证实。")
        for number, issue in enumerate(report.issues, start=1):
            with st.container(border=True, key=f"issue_{number}"):
                st.markdown(f"### {number:02d} · {issue.category}")
                st.markdown("**原文引用**")
                st.text(issue.quote)
                if not issue.quote.strip() or issue.quote not in article:
                    st.warning("此引用未能在原文中逐字匹配，请核对后再采纳。")
                st.markdown("**原因解释**")
                st.text(issue.explanation)
                st.markdown("**修改建议**")
                st.text(issue.suggestion)

    if valid_numeric:
        checks = check_pass_rates(numeric_article)
        with st.container(border=True, key="numeric_results"):
            st.markdown("### 独立数值校验")
            st.caption("本地计算 · 无需密钥 · 与 AI 判断分别展示")
            if not checks:
                st.caption("暂未匹配支持的完整句式，不能据此判断文章中的数字正确。展开左侧句式说明查看示例。")
            else:
                labels = {"match": "✅ 数值一致", "mismatch": "❌ 数值不一致", "invalid": "⚠️ 数据无法计算"}
                for index, check in enumerate(checks, start=1):
                    if index > 1:
                        st.divider()
                    st.markdown(f"**数值校验 {index} · {labels[check.status]}**")
                    st.text("原文：" + check.quote)
                    if check.formula:
                        st.code(check.formula, language="text")
                    st.text(check.explanation)

    if not valid_review and not valid_numeric:
        st.html("""<div class="tl-empty"><div class="tl-orbit"><span>◎</span></div><h3>把疑问，变成有据可查的发现</h3><p>选择左侧示例或输入文章，开始第一次审查。</p><div class="tl-empty-flow"><span>原文引用</span><b>→</b><span>原因解释</span><b>→</b><span>修改建议</span></div><div class="tl-empty-note">想先试试？选择「数字冲突」，再点击「仅校验数字」。</div></div>""")

st.html('<div class="tl-footer"><span>TruthLens · 真理镜头</span><span>让判断有依据，让修改有方向。</span></div>')
