"""Start of the Streamlit app: sign-in, navigation and the open dataset.

Run from the project root with:  streamlit run dashboard/app.py

This file only decides what to show. Pages live in the other files of this folder, and
calculations live in src/.
"""

import sys
from pathlib import Path

import streamlit as st

# Streamlit adds dashboard/ to the import path, not the project root,
# so we add the root ourselves to make "from src import ..." work.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from dashboard.auth_view import require_sign_in, show_settings  # noqa: E402
from dashboard.copilot_view import show_copilot  # noqa: E402
from dashboard.customer_view import show_customers  # noqa: E402
from dashboard.data_view import (  # noqa: E402
    show_preparation,
    show_quality,
    show_upload,
    show_welcome,
)
from dashboard.database_view import show_database  # noqa: E402
from dashboard.datasets import OpenData, open_dataset  # noqa: E402
from dashboard.explore_view import show_explore  # noqa: E402
from dashboard.finance_view import show_finance_page  # noqa: E402
from dashboard.forecast_view import show_forecasting  # noqa: E402
from dashboard.kpi_view import escape  # noqa: E402
from dashboard.navigation import get_sections  # noqa: E402
from dashboard.overview_view import show_overview_page  # noqa: E402
from dashboard.products_view import show_products_page  # noqa: E402
from dashboard.report_view import show_reports  # noqa: E402
from dashboard.sales_view import show_sales_page  # noqa: E402
from dashboard.selection import use_stored_dataset  # noqa: E402
from dashboard.sql_view import show_sql_copilot  # noqa: E402
from dashboard.theme import apply_theme  # noqa: E402
from src import sample_data  # noqa: E402
from src.app_mode import is_public_demo  # noqa: E402
from src.data_loader import DataLoadError  # noqa: E402

ASSETS = Path(__file__).with_name("assets")
ANALYSIS_PAGES = {
    "Overview": show_overview_page,
    "Sales": show_sales_page,
    "Products": show_products_page,
    "Finance": show_finance_page,
    "Customers": show_customers,
    "Forecasting": show_forecasting,
}
# Pages about the open dataset.
SOURCE_PAGES = {
    "AI Copilot": show_copilot,
    "Executive Reports": show_reports,
}
# Pages that need the original data as well.
DATA_PAGES = {
    "Explore": show_explore,
    "Data Quality": show_quality,
    "Cleaning": show_preparation,
}
# Pages that also work without a dataset.
OTHER_PAGES = {
    "SQL Copilot": show_sql_copilot,
    "Database": show_database,
    "Settings": show_settings,
}
# With a dataset, these pages draw their own title, next to the buttons.
PAGES_WITH_HEADER = {*ANALYSIS_PAGES, "Explore"}
# The oldest version with the options this app uses; see requirements.txt.
MIN_STREAMLIT = (1, 69)


def main() -> None:
    st.set_page_config(
        page_title="AI Business Intelligence Copilot", page_icon="📊", layout="wide"
    )
    apply_theme()
    if not is_streamlit_supported(st.__version__):
        show_environment_help()
        return
    st.logo(ASSETS / "logo.svg", icon_image=ASSETS / "icon.svg", size="large")

    is_allowed = require_sign_in()
    data, problem = None, ""
    sections = get_sections()
    pages = {
        name: st.Page(
            lambda name=name: show_page(name, data, problem), title=name,
            icon=f":material/{icon}:", url_path=address, default=name == "Overview",
        )
        for section in sections.values() for name, (icon, address) in section.items()
    }  # fmt: skip
    menu = {title: [pages[name] for name in section] for title, section in sections.items()}
    # Without navigation, Streamlit would report the address of a page as unknown.
    page = st.navigation(menu, position="sidebar" if is_allowed else "hidden",
                         expanded=True)  # fmt: skip
    if not is_allowed:
        return
    wish = st.session_state.pop("go_to", None)
    if wish in pages:  # The public demo has fewer pages.
        st.switch_page(pages[wish])

    if is_public_demo() and "demo_started" not in st.session_state:
        st.session_state["demo_started"] = True
        use_stored_dataset(sample_data.SAMPLE_NAME, sample_data.make_sample_data())
    try:
        data = open_dataset()
    except DataLoadError as error:
        problem = str(error)
    show_status(data)
    page.run()


def show_page(name: str, data: OpenData | None, problem: str) -> None:
    """Show one page, or the welcome text when it needs a dataset."""
    if data is None or name not in PAGES_WITH_HEADER:
        st.title(name)
    if problem:
        st.error(problem)
    if name in OTHER_PAGES:
        OTHER_PAGES[name](data.source if data else None)
    elif name == "Upload":
        show_upload(data)
    elif data is None:
        show_welcome()
    elif name in ANALYSIS_PAGES:
        ANALYSIS_PAGES[name](data.source)
    elif name in SOURCE_PAGES:
        SOURCE_PAGES[name](data.source)
    else:
        DATA_PAGES[name](data)


def show_status(data: OpenData | None) -> None:
    """Show the open dataset at the bottom of the sidebar."""
    with st.sidebar.container(key="dataset_status"):
        if is_public_demo():
            st.caption("**Public demo.** Do not upload confidential data.")
        if data is None:
            st.caption("No dataset is open")
            return
        st.markdown(f"**{escape(data.source.name)}**")
        is_changed = bool(data.source.changes) or data.source.data is not data.original
        state = "Changed" if is_changed else "Original"
        st.caption(f"{len(data.source.data):,} rows | {state} data")


def is_streamlit_supported(version: str) -> bool:
    major, minor = version.split(".")[:2]
    return (int(major), int(minor)) >= MIN_STREAMLIT


def show_environment_help() -> None:
    """Explain how to start the app with the right packages."""
    needed = ".".join(str(number) for number in MIN_STREAMLIT)
    st.error(
        f"This app needs Streamlit {needed} or newer, but it is running on "
        f"{st.__version__}. It was probably started outside its Conda environment."
    )
    st.write("Stop the app with Ctrl+C, then run this in the project folder:")
    st.code(
        "conda activate bi-copilot\n"
        "python -m streamlit run dashboard/app.py --server.address localhost",
        language="powershell",
    )
    # The path shows which Python was used by mistake.
    st.write("The app is currently running on this Python:")
    st.code(sys.executable, language=None)


main()
