"""Load the few style rules that Streamlit's theme settings cannot express."""

from pathlib import Path

import streamlit as st

STYLE_FILE = Path(__file__).with_name("style.css")


def apply_theme() -> None:
    st.html(STYLE_FILE)
