from pathlib import Path
from time import monotonic_ns
import streamlit as st

from library_center import library_page, report_page
from paper_ui import render_paper_check
from proofreading_ui import render_proof
from workbench import home, render_workbench
from professional_services import service_entry, service_footer

st.set_page_config(page_title="TruthLens · 真理镜头", page_icon="◎", layout="wide", initial_sidebar_state="collapsed")
st.html("<style>" + Path(__file__).with_name("ui.css").read_text(encoding="utf-8") + "</style>")

def clear_connection_results():
    for key in ("live_result", "validation_ai_result"):
        st.session_state.pop(key, None)

with st.sidebar:
    st.subheader("连接设置")
    st.caption("AI 审查需要连接 OpenAI。本地数值校验可直接使用。")
    st.text_input(
        "OpenAI API Key", type="password", key="connection_key", on_change=clear_connection_results,
        help="仅供当前页面会话使用，不写入代码或文件；留空时使用启动环境中的密钥。",
    )
    st.caption("密钥只用于连接 OpenAI，请勿发送到聊天或录屏中。")
    st.divider()
    st.markdown("**审查范围**")
    st.caption("稿件审查支持全文内容审查与格式校对。")

def workspace():
    home(pages)

def project():
    render_workbench(pages, "project")

def new():
    render_workbench(pages, "new")

def revision():
    render_workbench(pages, "revision")

def edit():
    render_workbench(pages, "edit")

def issues():
    render_workbench(pages, "issues")

def original():
    render_workbench(pages, "original")

def sources():
    render_workbench(pages, "sources")

def versions():
    render_workbench(pages, "versions")

def validation():
    render_workbench(pages, "validation")

pages = {
    "home": st.Page(workspace, title="论文工作台", default=True),
    "single": st.Page("views/single.py", title="稿件审查", url_path="single"),
    "compare": st.Page("views/compare.py", title="双文对照", url_path="compare"),
    "match": st.Page(render_paper_check, title="论文查重", url_path="match"),
    "library": st.Page(library_page, title="文献中心", url_path="library"),
    "reports": st.Page(report_page, title="报告中心", url_path="reports"),
    "proof": st.Page(render_proof, title="稿件审查 · 格式校对", url_path="proof"),
}
for fn, title in [(project,"论文项目"), (new,"建立论文项目"), (revision,"上传修改稿"),
                  (edit,"修改与复检"),
                  (issues,"逐条复核"), (original,"原文定位"), (sources,"项目查重报告"), (versions,"与上一稿对照"),
                  (validation,"检测样例与实测结果")]:
    pages[fn.__name__] = st.Page(fn, title=title, url_path=fn.__name__)
page = st.navigation(list(pages.values()), position="hidden")
if page.url_path == "match":
    from chinese_fulltext import warm_public_indexes
    warm_public_indexes()
navigation_script = Path(__file__).with_name("navigation.js").read_text(encoding="utf-8")
st.html('<div class="tl-nav-status" role="status" aria-live="polite"></div>'
        f'<script>{navigation_script}</script>', unsafe_allow_javascript=True)
on_home = not page.url_path
on_tool = page.url_path in {"single", "compare", "match", "proof", "library", "reports"}
motion_preference = "home_background" if on_home else "work_background"
motion_toggle = f"_{motion_preference}"


def save_motion_preference():
    st.session_state[motion_preference] = st.session_state[motion_toggle]


with st.sidebar:
    play_background = st.toggle("播放动态背景", value=st.session_state.get(motion_preference, True),
                                key=motion_toggle, on_change=save_motion_preference)
backdrop_class = "tl-backdrop tl-backdrop--linear"
if on_tool:
    backdrop_class += " tl-backdrop--tool"
motion = "<canvas></canvas>" if play_background else ""
st.html(f'<div class="{backdrop_class}" aria-hidden="true">{motion}</div>')
if play_background:
    import streamlit.components.v1 as components

    orbit_script = Path(__file__).with_name("star-trail.js").read_text(encoding="utf-8-sig")
    with st.container(key="orbit_driver"):
        components.html(f"<script>{orbit_script}</script>", height=0)

with st.container(horizontal=True, key="masthead", horizontal_alignment="distribute", vertical_alignment="center"):
    with st.container(key="brand_link", width="content"):
        st.page_link(pages["home"], label="TruthLens")
    with st.container(horizontal=True, width="content", key="tool_nav"):
        for tool in ("single", "compare", "match", "library", "reports"):
            st.page_link(pages[tool], label=pages[tool].title)
    with st.container(key="service_nav",width="content"):
        service_entry(page.url_path)
if page.url_path:
    with st.container(key="tool_workspace" if on_tool else "detail"):
        with st.container(key="back_to_workspace", width="content"):
            st.page_link(pages["home"], label="← 论文工作台")
        page.run()
        if page.url_path == "match":
            st.page_link(pages["validation"], label="查看查重实测与漏检样例 →")
else:
    page.run()
    service_footer()
st.html(f'<div class="tl-page-ready" data-revision="{monotonic_ns()}" hidden></div>')
