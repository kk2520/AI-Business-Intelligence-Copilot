"""Streamlit dashboard: upload, inspect, clean and analyse a dataset.

Run from the project root with:  streamlit run dashboard/app.py

This file only handles the user interface. Calculations live in src/.
"""

import sys
from pathlib import Path

import pandas as pd
import plotly.express as px
import streamlit as st

# Streamlit adds dashboard/ to the import path, not the project root,
# so we add the root ourselves to make "from src import ..." work.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src import analytics, data_loader  # noqa: E402
from src.data_cleaner import CleaningOptions, clean_data  # noqa: E402

CHART_COLOR = "#257de0"
MAX_CATEGORIES_SHOWN = 10

MISSING_VALUE_CHOICES = {
    "Keep them": "keep",
    "Remove rows that have any": "drop_rows",
    "Fill (numbers: median, text: 'Unknown')": "fill",
}
AGGREGATION_CHOICES = {
    "Sum": "sum",
    "Average": "mean",
    "Median": "median",
    "Count of values": "count",
}


# Streamlit re-runs this whole script on every click. Caching avoids parsing
# the same file again; max_entries and ttl limit how long data stays in memory.
@st.cache_data(max_entries=5, ttl="1h", show_spinner="Reading file...")
def load_file(content: bytes, file_name: str, sheet_name: str | None) -> pd.DataFrame:
    return data_loader.load_file(content, file_name, sheet_name)


@st.cache_data(max_entries=5, ttl="1h", show_spinner="Opening workbook...")
def list_excel_sheets(content: bytes) -> list[str]:
    return data_loader.list_excel_sheets(content)


def main() -> None:
    st.set_page_config(
        page_title="AI Business Intelligence Copilot", page_icon="📊", layout="wide"
    )
    st.title("AI Business Intelligence Copilot")
    st.caption("Upload a business dataset to check its quality, clean it and explore it.")

    try:
        original = load_dataset_from_sidebar()
    except data_loader.DataLoadError as error:
        st.error(str(error))
        return

    if original is None:
        st.info("Upload a CSV or Excel file in the sidebar to get started.")
        return

    cleaned = st.session_state.get("cleaned_data")
    df = original if cleaned is None else cleaned

    show_dataset_status(is_cleaned=cleaned is not None)
    show_overview(df)

    preview, quality, cleaning, analysis = st.tabs(
        ["Preview", "Data quality", "Clean data", "Analytics"]
    )
    with preview:
        show_preview(df)
    with quality:
        show_data_quality(df)
    with cleaning:
        show_cleaning(original)
    with analysis:
        show_analytics(df)


def load_dataset_from_sidebar() -> pd.DataFrame | None:
    """Show the upload controls and return the chosen dataset, if any."""
    with st.sidebar:
        st.header("Your data")
        uploaded = st.file_uploader("CSV or Excel file", type=["csv", "xlsx", "xlsm"])
        st.caption("Files are processed in memory and are not saved to disk.")
        if uploaded is None:
            forget_cleaned_data()
            return None

        content = uploaded.getvalue()
        sheet_name = None
        if data_loader.is_excel_file(uploaded.name):
            sheet_name = st.selectbox("Sheet", list_excel_sheets(content))

    # A different file or sheet makes earlier cleaning results out of date.
    dataset_id = (uploaded.file_id, sheet_name)
    if st.session_state.get("dataset_id") != dataset_id:
        forget_cleaned_data()
        st.session_state["dataset_id"] = dataset_id

    return load_file(content, uploaded.name, sheet_name)


def forget_cleaned_data() -> None:
    st.session_state.pop("cleaned_data", None)
    st.session_state.pop("cleaning_report", None)


def show_dataset_status(is_cleaned: bool) -> None:
    # The container is always created, even when empty. Otherwise the banner would
    # shift the tabs below it, and Streamlit would jump back to the first tab.
    banner = st.container()
    if is_cleaned:
        message, button = banner.columns([4, 1], vertical_alignment="center")
        message.success("You are viewing the **cleaned** data.")
        button.button("Back to original", on_click=forget_cleaned_data, width="stretch")


def show_overview(df: pd.DataFrame) -> None:
    overview = analytics.get_overview(df)
    rows, columns, missing, duplicates = st.columns(4)
    rows.metric("Rows", f"{overview.rows:,}")
    columns.metric("Columns", f"{overview.columns:,}")
    missing.metric(
        "Missing cells",
        f"{overview.missing_cells:,}",
        help=f"{overview.missing_percent:.1f}% of all cells",
    )
    duplicates.metric(
        "Duplicate rows",
        f"{overview.duplicate_rows:,}",
        help="Rows that exactly repeat an earlier row",
    )


def show_preview(df: pd.DataFrame) -> None:
    if df.empty:
        st.warning("There are no rows left. Go back to the original data.")
        return
    row_count = st.select_slider("Rows to show", options=[10, 25, 50, 100, 500])
    st.dataframe(df.head(row_count), width="stretch", hide_index=True)


def show_data_quality(df: pd.DataFrame) -> None:
    st.subheader("Columns")
    st.dataframe(
        analytics.get_column_profile(df),
        width="stretch",
        hide_index=True,
        column_config={"Missing %": st.column_config.NumberColumn(format="%.1f%%")},
    )

    st.subheader("Duplicate rows")
    duplicates = df[df.duplicated(keep=False)]
    if duplicates.empty:
        st.write("No duplicate rows found.")
    else:
        st.caption("Every copy is listed, including the first. Showing up to 100 rows.")
        st.dataframe(duplicates.head(100), width="stretch")


def show_cleaning(original: pd.DataFrame) -> None:
    st.caption("Cleaning always starts from the original data. Your file is not changed.")
    with st.form("cleaning_form"):
        column_names = st.checkbox("Standardize column names (total_sales)", value=True)
        trim_text = st.checkbox("Trim spaces around text", value=True)
        remove_empty = st.checkbox("Remove empty rows and columns", value=True)
        remove_duplicates = st.checkbox("Remove duplicate rows", value=True)
        missing_values = st.radio("Missing values", list(MISSING_VALUE_CHOICES))
        st.caption("Filling or removing missing values changes totals and averages.")
        submitted = st.form_submit_button("Clean data", type="primary")

    if submitted:
        options = CleaningOptions(
            standardize_column_names=column_names,
            trim_text=trim_text,
            remove_empty=remove_empty,
            remove_duplicates=remove_duplicates,
            missing_values=MISSING_VALUE_CHOICES[missing_values],
        )
        cleaned, report = clean_data(original, options)
        st.session_state["cleaned_data"] = cleaned
        st.session_state["cleaning_report"] = report
        st.rerun()  # Redraw the page so every tab uses the cleaned data.

    if "cleaned_data" in st.session_state:
        st.subheader("What changed")
        for change in st.session_state["cleaning_report"] or ["Nothing needed cleaning."]:
            st.text(f"• {change}")  # st.text: column names may contain Markdown.
        st.download_button(
            "Download cleaned CSV",
            # utf-8-sig lets Excel display accented characters correctly.
            data=st.session_state["cleaned_data"].to_csv(index=False).encode("utf-8-sig"),
            file_name="cleaned_data.csv",
            mime="text/csv",
        )


def show_analytics(df: pd.DataFrame) -> None:
    numeric_columns = analytics.get_numeric_columns(df)
    if not numeric_columns:
        st.info("This dataset has no numeric columns to analyse.")
        return

    st.subheader("Descriptive statistics")
    st.dataframe(analytics.get_numeric_summary(df), width="stretch", hide_index=True)

    st.subheader("Distribution")
    column = st.selectbox("Numeric column", numeric_columns)
    histogram = px.histogram(
        df, x=column, nbins=30, color_discrete_sequence=[CHART_COLOR]
    )
    histogram.update_layout(yaxis_title="Rows", bargap=0.05)
    st.plotly_chart(histogram, width="stretch")

    st.subheader("Compare categories")
    category_columns = analytics.get_category_columns(df)
    if not category_columns:
        st.info("No column with 50 or fewer distinct values is available to group by.")
        return
    show_category_chart(df, category_columns, numeric_columns)


def show_category_chart(
    df: pd.DataFrame, category_columns: list[str], numeric_columns: list[str]
) -> None:
    left, middle, right = st.columns(3)
    category = left.selectbox("Group by", category_columns)
    metric = middle.selectbox("Metric", numeric_columns)
    label = right.selectbox("Calculation", list(AGGREGATION_CHOICES))

    result = analytics.aggregate_by_category(
        df, category, metric, AGGREGATION_CHOICES[label]
    )
    top = result.head(MAX_CATEGORIES_SHOWN)
    if len(result) > len(top):
        st.caption(f"Showing the top {len(top)} of {len(result)} categories.")

    value_title = f"{label} of {metric}"
    chart = px.bar(
        top,
        x="value",
        y="category",
        orientation="h",
        text_auto=",.4~s",
        labels={"value": value_title, "category": category},
        color_discrete_sequence=[CHART_COLOR],
    )
    # "category" keeps labels such as "2024" from being treated as numbers;
    # "reversed" puts the largest bar at the top.
    chart.update_yaxes(type="category", autorange="reversed")
    st.plotly_chart(chart, width="stretch")


main()
