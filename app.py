
import os
import re
import traceback

import streamlit as st
from openai import OpenAI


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

                response = client.responses.create(
                    model="gpt-4.1-mini",
                    instructions="""你是TruthLens逻辑审查助手。
请审查用户提供的文章，重点检查：
1. 前后表述是否自相矛盾
2. 数字、比例及计算是否存在冲突
3. 结论是否有充分的论据支持
4. 是否存在明显的逻辑推理漏洞

请用中文输出：
一、审查结论
二、发现的问题（引用原文并解释）
三、修改建议

如果没有发现明显问题，请明确说明。
不要编造事实，不要将无法核实的内容直接判定为虚假。""",
                    input=article
                )

                st.success("智能审查完成！")
                st.markdown(response.output_text)

            except Exception as e:
                status = getattr(e, "status_code", None)
                st.error(f"API调用失败（HTTP {status}）" if status else "API调用失败")
                with st.expander("查看错误详情（密钥已隐藏）", expanded=True):
                    st.code(safe_error_details(e, client), language="text")
