from html import escape

import streamlit as st


def marked(text, start, end):
    before = escape(text[max(0, start-100):start])
    after = escape(text[end:end+100])
    return before + "<mark>" + escape(text[start:end]) + "</mark>" + after


def reader(left_title, left_body, right_title, right_body):
    def panel(title, content):
        return (f'<article class="tl-paper"><header>{escape(title)}</header>'
                f'<div class="excerpt">{content}</div></article>')
    st.html('<div class="tl-reader">' + panel(left_title,left_body)
            + panel(right_title,right_body) + '</div>')


def choose(count, label, format_item, key):
    def step(delta):
        st.session_state[key] = max(0, min(count-1, st.session_state[key]+delta))
    selected = st.selectbox(label, range(count), format_func=format_item, key=key)
    if count > 1:
        with st.container(horizontal=True):
            st.button("← 上一处", key=key+"_back", disabled=selected==0,
                      on_click=step,args=(-1,))
            st.button("下一处 →", key=key+"_next", disabled=selected==count-1,
                      on_click=step,args=(1,))
    return selected
