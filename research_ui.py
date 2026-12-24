"""Detection centre inputs and evidence display."""
from concurrent.futures import ThreadPoolExecutor
import os

import streamlit as st

import chapter_review
from research_checks import TEMPLATE, OBSERVATIONS

POOL=ThreadPoolExecutor(max_workers=2,thread_name_prefix="chapter-pairs")


def source_picker(draft_id):
    with st.expander("用原始数据核对论文（可选）"):
        st.caption("使用 UTF-8 CSV，上传前请去除姓名、学号等身份信息。下方两种模板均可自动识别。")
        summary,detail=st.columns(2)
        for col,label,sample in ((summary,"指标汇总",TEMPLATE),(detail,"逐行记录",OBSERVATIONS)):
            with col:
                st.markdown(f"**{label}**")
                st.code(sample.strip(),language="text")
                st.download_button(f"下载{label}模板",sample.encode("utf-8-sig"),f"TruthLens-{label}.csv",
                                   "text/csv",key=f"source_template_{label}_{draft_id}",on_click="ignore")
        st.caption("汇总表按对象、指标和单位比对。逐行表每行代表一人，系统按组计算人数、通过人数和通过率。")
        upload=st.file_uploader("核对数据 CSV",type=["csv"],max_upload_size=1,key=f"source_csv_{draft_id}")
        st.caption("只在本机核对。报告保存命中值与行号，不保存整份 CSV，也不将它发给 AI。")
    if upload:
        st.caption("已选核对数据 · "+upload.name)
    return upload


def evidence(data):
    info=data.get("research")
    if not info:
        st.caption("历史稿件未记录图表和数据核对范围，上传修改稿可执行新版检查。")
        return
    numbers=info["counts"]
    st.markdown("#### 数据与图表核对")
    left=f"读取 {info['values']} 个图表数值" if info["values"] else "未读取到可核对的图表数值"
    right=(f"已对照 {info['linked']} / {info['provided']} 项来源指标" if info["provided"]
           else "未提供原始数据，无法核实数据来源")
    st.caption(f"{left}　·　{right}")
    if numbers:
        st.write("　·　".join(f"{name} {n} 项" for name,n in numbers.items()))
    with st.expander("查看核对依据与未检查项",expanded=bool(info["notes"] or info["provided"])):
        st.caption("一致只说明给定记录与稿件在所示精度下相符。记录本身是否真实、完整，仍需作者核实。")
        for rule,example in info["examples"].items():
            st.text(f"{rule} · 一致示例\n{example}")
        for note in info["notes"]:
            st.text(note)
        st.caption("Word 支持带相邻题注的表格和有数值缓存的原生图表。截图、扫描件、外部工作簿未核验。")


def ai_panel(key,data):
    parts,available,shortened=chapter_review.prepare(data["rows"])
    vid=key[1]
    result=data.get("chapter_ai")
    st.markdown("#### AI 跨章节审查")
    if result:
        st.caption(f"{result['time']} · {result['model']} · 送审 {result['used']}/{result['available']} 段，"
                   f"其中 {result['shortened']} 段节选 · {result['count']} 条已定位")
        if result["dropped"]:
            st.warning(f"有 {result['dropped']} 条输出未满足双引文要求、重复或超出展示上限，已过滤。")
        if not result["count"] and not result["dropped"]:
            st.write("在已送审段落中未发现有两处原文支持的逻辑冲突。")
    if len(parts)<2:
        st.caption("需要至少两段各含 6 个字符的正文。保留章节标题有助于对照方法与结论。")
        return
    titles=list(dict.fromkeys(p["章节"] for p in parts.values()))
    st.caption(f"对照研究范围、因果推断和结论。识别到 {len(titles)} 个章节分区，拟发送 {len(parts)}/{available} 个正文段落，"
               f"其中 {shortened} 段节选。仅有一个分区时按段落对照。")
    preview=st.expander("预览将发送的段落",key=f"ai_preview_{vid}",on_change="rerun")
    if preview.open:
        with preview:
            st.text("\n".join(f"第 {i} 段 · {p['章节']}\n{p['原文']}" for i,p in parts.items()))
    name=f"chapter_job_{vid}"
    task=st.session_state.get(name)
    if task and task[0]!=key:
        task=None
    if task:
        @st.fragment(run_every=1)
        def poll():
            if not task[1].done():
                st.info("AI 正在对照章节，可先查看本机结果。")
                return
            st.session_state.pop(name,None)
            try:
                if task[1].result():
                    st.rerun()
                else:
                    st.warning("稿件已变更，请重新打开报告。")
            except Exception:
                st.session_state[f"chapter_error_{vid}"]=True
                st.rerun()
        poll()
        return
    if st.session_state.get(f"chapter_error_{vid}"):
        st.error("AI 审查未完成或返回的引文无法定位，原有报告已保留。请核对密钥、网络或额度后重试。")
    st.caption(f"点击后向 OpenAI 发送预览中的文字，使用 {chapter_review.MODEL}，可能产生 API 费用。")
    api_key=(st.session_state.get("connection_key") or os.getenv("OPENAI_API_KEY","")).strip()
    if not api_key:
        st.caption("在左侧「连接设置」填写密钥即可启用。")
    if st.button("重新审查并更新 AI 结果" if result else "启动 AI 跨章节审查",
                 disabled=not api_key,key=f"chapter_start_{vid}"):
        st.session_state.pop(f"chapter_error_{vid}",None)
        st.session_state[name]=(key,POOL.submit(chapter_review.run,key,api_key,parts,available,shortened))
        st.rerun()
