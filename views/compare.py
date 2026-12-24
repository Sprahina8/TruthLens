import os
import streamlit as st
from compare_ui import render_compare

render_compare((st.session_state.get("connection_key") or os.getenv("OPENAI_API_KEY", "")).strip())
