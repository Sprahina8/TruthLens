"""Per-tab draft and report state. Never write unpublished manuscripts to a shared cache."""
import streamlit as st

from match_review_ui import reset_review

DRAFT_KEYS = (
    "match_mode", "paper_subject", "match_text", "match_reference_text", "match_rule",
    "paper_scope", "custom_scope", "paper_offline", "paper_extended", "paper_chapters",
    "paper_include", "paper_local", "paper_cross", "paper_verify", "paper_ai",
    "personal_selection", "academic_selection",
)
REPORT_KEYS = (
    "match_run", "archive_title", "paper_report", "paper_empty_scope", "paper_extra",
    "confirmed_citations", "match_confirmed_spans", "match_candidate_spans",
    "match_submitted", "match_bib_range", "match_bib_body", "match_bib_input", "match_bib_lines",
    "paper_token_k", "report_details", "paper_cells", "paper_source_links", "discovery_notes",
    "integrity_notes", "paper_coverage", "match_report_view", "match_times","export_pdf_current",
)
VIEW_KEYS = ("match_review_chapter", "match_review_source", "match_review_order", "match_review_include_common",
             "match_review_query","match_review_mode","match_review_sem_query","match_review_sem_label",
             "match_review_sem_chapter","match_review_sem_page","match_review_sem_index",
             "match_review_page", "evidence_index", "report_block", "match_bib_input")


def restore_draft():
    state = st.session_state
    for bucket in ("match_draft", "match_report_view"):
        for key, value in state.get(bucket, {}).items():
            if key not in state:
                state[key] = value


def remember_report_view():
    state = st.session_state
    state.match_report_view = {key:state[key] for key in VIEW_KEYS if key in state}


def remember_draft():
    state = st.session_state
    draft = state.setdefault("match_draft", {})
    for key in DRAFT_KEYS:
        if key in state:
            draft[key] = state[key]


def restrict_selection(key, choices):
    if key in st.session_state:
        selected = st.session_state[key]
        valid = [item for item in selected if item in choices]
        if valid != selected:
            st.session_state[key] = valid


def clear_report():
    reset_review()
    for key in REPORT_KEYS:
        st.session_state.pop(key, None)


def clear_draft():
    clear_report()
    for key in (*DRAFT_KEYS, "match_draft", "match_uploads", "paper_file", "match_files","match_reference_memo"):
        if key != "paper_offline":
            st.session_state.pop(key, None)


def _upload_changed(key):
    # An explicit removal in the uploader must also discard the fallback.
    uploads = st.session_state.setdefault("match_uploads", {})
    if st.session_state.get(key):
        uploads[key] = st.session_state[key]
    else:
        uploads.pop(key, None)


def draft_upload(label, key, types, multiple=False):
    uploads = st.session_state.setdefault("match_uploads", {})
    current = st.file_uploader(label, type=types, max_upload_size=32, key=key,
                               accept_multiple_files=multiple, on_change=_upload_changed, args=(key,))
    if current:
        uploads[key] = current
        return current
    # Streamlit cannot programmatically refill a file picker after page navigation.
    saved = uploads.get(key)
    if saved:
        names = "、".join(f.name for f in saved) if multiple else saved.name
        st.text(f"沿用本次会话的文件 · {names}")
        st.button("移除暂存的参考资料" if multiple else "移除暂存的论文",
                  key="forget_" + key, on_click=uploads.pop, args=(key,None))
        st.caption("重新上传会替换这里的暂存文件。")
        return saved
    return current


def snapshot(field, rule, paper, reference, upload, files, personal, selected, options):
    def identity(f):
        return f.file_id, f.name
    return (field, rule, paper, reference, identity(upload) if upload else None,
            tuple(map(identity, files)), tuple(personal), tuple(selected), tuple(options.items()))
