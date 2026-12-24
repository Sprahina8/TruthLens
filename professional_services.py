"""Optional, contact-only services. Never read manuscript or report state."""
import os
from html import escape
from urllib.parse import urlencode, quote

import streamlit as st

EMAIL = os.environ.get("TRUTHLENS_CONTACT_EMAIL", "").strip()
SERVICES = {
    "查重解读": ("查重报告解读", "对照原文和来源，区分规范引用、常见表述与需要修改的重复片段，给出逐项建议。", "希望核对的报告内容"),
    "格式定制": ("学校格式适配", "对照学院或期刊模板，梳理标题层级、图表编号、参考文献等格式差异，列出修改清单。", "学校或期刊的格式要求"),
    "全文复核": ("论文全文复核", "按章节核对论证、数据与图表，指出前后不一致的位置，说明修改顺序和依据。", "希望重点复核的章节或问题"),
}


def default_service(route):
    if route in {"match", "reports", "sources", "validation"}:
        return "查重解读"
    if route == "proof":
        return "格式定制"
    return "全文复核"


def mailto(service):
    title,_,request = SERVICES[service]
    body = "\r\n".join([
        f"你好，我想咨询 TruthLens 的{title}服务。",
        "", "论文类型及大致字数：", request+"：", "期望完成时间：",
        "", "请告知服务范围、预计费用和所需时间，谢谢。",
    ])
    return "mailto:"+EMAIL+"?"+urlencode(
        {"subject":"TruthLens 服务咨询 · "+title,"body":body},quote_via=quote)


@st.dialog("专业服务咨询")
def service_dialog(route):
    with st.container(key="service_dialog"):
        st.caption("付费服务按需求报价。先沟通范围、费用与时间，再决定是否委托。")
        service=st.segmented_control("选择需要的服务",list(SERVICES),required=True,
                                     default=default_service(route),label_visibility="collapsed",
                                     key="service_choice",width="stretch")
        title,description,_=SERVICES[service]
        st.html(f'<div class="tl-service-detail"><h3>{title}</h3><p>{description}</p></div>')
        link=escape(mailto(service),quote=True)
        st.html(f'<a class="tl-service-email" href="{link}" target="_self">写邮件咨询<span aria-hidden="true">↗</span></a>')
        st.caption("也可以复制邮箱，用常用邮箱联系我们。")
        st.code(EMAIL,language=None)
        st.caption("邮件由你确认后发送。初次咨询只需说明需求，无需附上论文或个人证件。")


@st.fragment
def service_entry(route, *, footer=False):
    if not EMAIL:
        return
    key="service_contact" if footer else "service_open"
    if st.button("联系我们" if footer else "专业服务",key=key,
                 icon=":material/arrow_forward:" if footer else ":material/forum:",
                 icon_position="right" if footer else "left",width="content"):
        st.session_state.service_choice=default_service(route)
        service_dialog(route)


def service_footer():
    if not EMAIL:
        return
    with st.container(horizontal=True,vertical_alignment="center",horizontal_alignment="distribute",
                      key="service_footer"):
        st.html('<div class="tl-service-intro"><h2>需要人工复核？</h2>'
                '<p>查重报告解读、学校格式适配和论文全文复核均可单独咨询，按需求付费。</p></div>',width="content")
        service_entry("",footer=True)

