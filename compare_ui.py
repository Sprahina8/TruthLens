"""Streamlit view for the two-document comparison."""

from dataclasses import dataclass, field

import streamlit as st
from openai import OpenAI

from compare import DEMO_A, DEMO_B, Difference, ImageReading, compare_ai, compare_images, compare_local, picture_sources
from compare_inputs import FILE_TYPES, MAX_TEXT, Material, Picture, read_material
from review import ReviewUnavailable


@dataclass
class Comparison:
    inputs: tuple
    mode: str
    status: str
    items: list[Difference]
    rejected: int = 0
    pictures: dict[str, Picture] = field(default_factory=dict)
    readings: dict[str, ImageReading] = field(default_factory=dict)
    notes: tuple[str, ...] = ()


def _load_demo():
    st.session_state["compare_a"], st.session_state["compare_b"] = DEMO_A, DEMO_B
    st.session_state["compare_upload_set"] = 1 + st.session_state.get("compare_upload_set", 0)
    st.session_state.pop("compare_results", None)
    st.session_state.pop("compare_carried_file", None)


def use_carried_manuscript():
    handoff = st.session_state.pop("compare_manuscript_handoff", None)
    if handoff is None:
        return
    text, file = handoff
    st.session_state["compare_a"] = text
    st.session_state["compare_carried_file"] = file
    st.session_state["compare_a_revision"] = st.session_state.get("compare_a_revision", 0) + 1
    st.session_state.pop("compare_results", None)


def collect_materials(a, b, files_a, files_b):
    materials = []
    for side, text, files in (("A", a, files_a), ("B", b, files_b)):
        try:
            material = read_material(text, files)
        except ValueError as exc:
            st.warning(f"材料 {side} · {exc}")
            return None
        if not (material.text or material.pictures):
            for note in material.notes:
                st.warning(f"材料 {side} · {note}")
            st.warning(f"请先粘贴材料 {side} 的正文，或上传该侧的文档或图片。")
            return None
        materials.append(material)
    return tuple(materials)


def run_comparison(api_key, a: Material, b: Material, inputs, local):
    notes = tuple(f"材料 {side} · {note}" for side, material in (("A", a), ("B", b)) for note in material.notes)
    if local:
        if a.pictures or b.pictures or a.notes or b.notes:
            for note in notes:
                st.warning(note)
            st.info("已发现图片。请使用「AI 图文对照」读取图片里的信息。")
            return None
        status, items = compare_local(a.text, b.text)
        return Comparison(inputs, "本地", status, items)

    if len(api_key) < 20 or not api_key.isascii() or any(c.isspace() for c in api_key):
        for note in notes:
            st.warning(note)
        st.warning("请在左侧「连接设置」填写 OpenAI API Key。")
        return None

    with st.spinner("正在核对两份材料的正文和图片……"):
        try:
            with OpenAI(api_key=api_key, timeout=60.0, max_retries=0) as client:
                if a.pictures or b.pictures:
                    items, rejected, readings = compare_images(client, a, b)
                    return Comparison(inputs, "AI 图文", "compared", items, rejected, picture_sources(a, b), readings, notes)
                items, rejected = compare_ai(client, a.text, b.text)
            return Comparison(inputs, "AI", "compared", items, rejected, notes=notes)
        except ReviewUnavailable as exc:
            st.warning(str(exc))
        except Exception:
            st.error("AI 对照未完成。请检查连接设置，或缩短材料、减少图片后重试。")
    return None


def show_source(container, source, quote, comparison):
    picture = comparison.pictures.get(source)
    if picture is None:
        container.markdown(f"**材料 {source[0]} 原文**")
    else:
        reading = comparison.readings[source]
        caption = "图片转录" if quote in reading.transcription else "图片观察"
        container.text(f"{source} · {caption} · {picture.name}")
        container.image(picture.data, width="stretch")
    container.text(quote)


def show_images(result):
    if not result.pictures:
        return
    st.caption(f"提交了 {len(result.pictures)} 张图片。图片转录和观察可与对应图片核对。")
    unread = [source for source in result.pictures if source not in result.readings
              or result.readings[source].unreadable
              or not (result.readings[source].transcription.strip() or result.readings[source].observations.strip())]
    if unread:
        st.warning(f"{'、'.join(unread)} 的部分或全部信息未能辨认，请打开图片核对。")
    panel = st.expander("查看图片识别内容", key="compare_image_details", on_change="rerun")
    if not panel.open:
        return
    with panel:
        for source, picture in result.pictures.items():
            reading = result.readings.get(source)
            image, evidence = st.columns(2)
            image.text(f"{source} · {picture.name}")
            image.image(picture.data, width="stretch")
            if reading and (reading.transcription.strip() or reading.observations.strip()):
                if reading.transcription.strip():
                    evidence.caption("图片转录")
                    evidence.text(reading.transcription)
                if reading.observations.strip():
                    evidence.caption("图片观察")
                    evidence.text(reading.observations)
            else:
                evidence.caption("未识别到清晰信息")


def render_compare(api_key):
    use_carried_manuscript()
    st.title("双文对照")
    st.caption("对照两份材料的正文、照片和图表，查看同一件事的表述差异。")
    editor = st.container(key="editor_panel")
    editor.button("载入模拟通知（不是真实赛事公告）", on_click=_load_demo, key="compare_load")
    left, right = editor.columns(2)
    a = left.text_area("材料 A", key="compare_a", height=200, max_chars=MAX_TEXT, placeholder="粘贴第一份材料")
    b = right.text_area("材料 B", key="compare_b", height=200, max_chars=MAX_TEXT, placeholder="粘贴第二份材料")
    upload_set = st.session_state.get("compare_upload_set", 0)
    revision_a = upload_set + st.session_state.get("compare_a_revision", 0)
    carried = st.session_state.get("compare_carried_file")
    if carried is not None:
        left.text(f"从稿件审查带入 · {carried.name}")
        left.button("移除带入的文件", on_click=st.session_state.pop, args=("compare_carried_file", None))
    files_a = left.file_uploader("上传材料 A 的文档或图片", type=FILE_TYPES, accept_multiple_files=True,
                                 max_upload_size=32, key=f"compare_files_a_{revision_a}")
    files_b = right.file_uploader("上传材料 B 的文档或图片", type=FILE_TYPES, accept_multiple_files=True,
                                  max_upload_size=32, key=f"compare_files_b_{upload_set}")
    editor.caption("PDF 限 32 MB，按提取的文字对照，扫描页使用本机 OCR。其他文件限 8 MB。Word 自动提取正文内的图片，也可单独上传照片，每侧最多 6 张。")
    editor.caption("AI 图文对照会将两侧正文和图片提交给已连接的 OpenAI 模型。本地对照只核对活动编号相同的通知中的报名截止和招募名额。")
    controls = editor.columns(2)
    local = controls[0].button("本地对照", key="compare_local")
    ai = controls[1].button("AI 图文对照", type="primary", key="compare_ai")
    inputs = (a, b, carried, tuple(file.file_id for file in files_a), tuple(file.file_id for file in files_b))
    if local or ai:
        st.session_state.pop("compare_results", None)
        material_a_files = files_a if carried is None else [carried, *files_a]
        materials = collect_materials(a, b, material_a_files, files_b)
        if materials:
            result = run_comparison(api_key, *materials, inputs, local)
            if result:
                st.session_state["compare_results"] = result
    saved = st.session_state.get("compare_results")
    if not isinstance(saved, Comparison):
        return
    if saved.inputs != inputs:
        st.info("材料已修改，请重新对照。")
        return
    messages = {
        "missing_scope": "本地对照需要两份材料各有一行明确且唯一的「活动编号」。普通段落请用 AI 对照。",
        "different_scope": "活动编号不同，本地模式不会把两件事当成同一件事。",
        "missing_fields": "没有找到双方都写明的支持字段，不能判断是否一致。",
    }
    if saved.status in messages:
        st.info(messages[saved.status])
        return
    heading = "AI 图文对照结果" if saved.mode == "AI 图文" else f"{saved.mode} 对照结果"
    st.subheader(heading)
    for note in saved.notes:
        st.warning(note)
    if saved.rejected:
        st.warning(f"{saved.rejected} 条模型结果因缺少对应的双侧证据而略过。")
    if not saved.items:
        st.info("这次没有显示差异。不代表两份材料完全一致，也不代表事实已核实。")
    for index, item in enumerate(saved.items, 1):
        with st.container(border=True):
            st.markdown(f"**{index:02d} · 待核对差异**")
            st.text(item.label)
            left, right = st.columns(2)
            show_source(left, item.source_a, item.quote_a, saved)
            show_source(right, item.source_b, item.quote_b, saved)
            st.text(item.explanation)
    show_images(saved)
