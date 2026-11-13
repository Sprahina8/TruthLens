
import os
import re
import traceback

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
    page_title="TruthLens - AI逻辑审查系统",
    page_icon="🔎",
    layout="wide"
)

st.title("🔎 TruthLens 真理镜头")
st.subheader("AI智能逻辑审查系统")

st.write("让AI帮助你发现文章中的逻辑矛盾、数据冲突和推理漏洞。")

with st.sidebar:
    st.subheader("API 连接设置")
    entered_key = st.text_input(
        "OpenAI API Key",
        type="password",
        help="在此粘贴完整密钥。仅供当前页面会话使用，不写入代码或文件；留空时使用启动环境中的密钥。",
    )
    st.caption("密钥只用于连接 OpenAI，请勿发送到聊天中。")

api_key = (entered_key or os.getenv("OPENAI_API_KEY", "")).strip()

article = st.text_area(
    "请输入需要分析的文章：",
    height=250,
    placeholder="在这里粘贴需要审查的文章..."
)

if st.button("🔍 开始智能审查"):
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
        with st.spinner("AI正在进行逻辑审查，请稍候..."):
            client = None
            try:
                client = OpenAI(api_key=api_key)

                report = review_article(client, article)
                st.session_state["review_result"] = {
                    "article": article,
                    "report": report.model_dump(),
                }

            except ReviewUnavailable as e:
                st.warning(str(e))
            except Exception as e:
                status = getattr(e, "status_code", None)
                st.error(f"API调用失败（HTTP {status}）" if status else "API调用失败")
                with st.expander("查看错误详情（密钥已隐藏）", expanded=True):
                    st.code(safe_error_details(e, client), language="text")


if st.button("🧮 仅校验数字（无需密钥）", key="check_numbers"):
    st.session_state.pop("numeric_article", None)
    if article.strip():
        st.session_state["numeric_article"] = article
    else:
        st.warning("请先输入需要校验的文章！")

with st.expander("数值校验支持哪些句式？"):
    st.text(SCOPE)
    st.text("示例：" + EXAMPLE)

numeric_article = st.session_state.get("numeric_article")
if numeric_article is not None:
    if numeric_article != article:
        st.info("文章已修改，请重新审查或校验数字，查看当前文章的结果。")
    else:
        checks = check_pass_rates(numeric_article)
        st.subheader("独立数值校验")
        st.caption("由本地 Python 根据原文计算，无需 API。此处结果与下方 AI 判断分别展示。")
        if not checks:
            st.caption("暂未匹配支持的完整句式，不能据此判断文章中的数字正确。展开上方说明查看示例。")
        else:
            labels = {"match": "✅ 数值一致", "mismatch": "❌ 数值不一致", "invalid": "⚠️ 数据无法计算"}
            for index, check in enumerate(checks, start=1):
                with st.container(border=True):
                    st.markdown(f"**数值校验 {index} · {labels[check.status]}**")
                    st.text("原文：" + check.quote)
                    if check.formula:
                        st.code(check.formula, language="text")
                    st.text(check.explanation)

saved_result = st.session_state.get("review_result")
if saved_result is not None:
    if saved_result["article"] != article:
        st.info("文章已修改，请重新点击“开始智能审查”查看这篇文章的结果。")
    else:
        report = ReviewReport.model_validate(saved_result["report"])
        st.success("智能审查完成！")
        st.subheader("AI 审查结论")
        st.text(report.summary)
        st.caption("结果仅针对当前文章中的逻辑与表达，未核验外部事实，请结合原文人工复核。")
        st.metric("AI 发现的疑似问题", len(report.issues))
        if not report.issues:
            st.info("AI 未发现明显逻辑问题。请同时查看独立数值校验；这不代表文章中的所有事实均已证实。")
        for number, issue in enumerate(report.issues, start=1):
            with st.container(border=True):
                st.subheader(f"问题 {number} · {issue.category}")
                st.markdown("**原文引用**")
                st.text(issue.quote)
                if not issue.quote.strip() or issue.quote not in article:
                    st.warning("此引用未能在原文中逐字匹配，请核对后再采纳。")
                st.markdown("**原因解释**")
                st.text(issue.explanation)
                st.markdown("**修改建议**")
                st.text(issue.suggestion)
