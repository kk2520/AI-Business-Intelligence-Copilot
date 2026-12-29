"""Streamlit dashboard: upload, inspect, convert, clean and analyse a dataset.

Run from the project root with:  streamlit run dashboard/app.py

This file only handles the user interface. Calculations live in src/.
"""

import sys
from dataclasses import replace
from pathlib import Path

import pandas as pd
import plotly.express as px
import streamlit as st

# Streamlit adds dashboard/ to the import path, not the project root,
# so we add the root ourselves to make "from src import ..." work.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from dashboard.auth_view import (  # noqa: E402
    require_sign_in,
    show_settings,
    write_audit,
)
from dashboard.chart_style import (  # noqa: E402
    CHART_COLOR,
    PERCENT_FORMAT,
    get_label_formats,
    style_chart,
)
from dashboard.business_view import show_business  # noqa: E402
from dashboard.copilot_view import show_copilot  # noqa: E402
from dashboard.customer_view import show_customers  # noqa: E402
from dashboard.forecast_view import show_forecasting  # noqa: E402
from dashboard.kpi_view import show_dashboard  # noqa: E402
from dashboard.database_view import show_database  # noqa: E402
from dashboard.report_view import show_reports  # noqa: E402
from dashboard.selection import Source, use_stored_dataset  # noqa: E402
from dashboard.sql_view import show_sql_copilot  # noqa: E402
from dashboard.theme import apply_theme  # noqa: E402
from src import (  # noqa: E402
    analytics,
    column_roles,
    data_loader,
    quality,
    sample_data,
    transformer,
)
from src.data_cleaner import (  # noqa: E402
    CleaningOptions,
    clean_data,
    standardize_names,
)
from src.report_excel import make_excel  # noqa: E402

DATA_PAGE = "Data and dashboard"
# Pages that analyse the current dataset.
ANALYSIS_PAGES = {
    "Business analytics": show_business,
    "Customer analytics": show_customers,
    "Forecasting": show_forecasting,
    "Executive reports": show_reports,
    "AI Copilot": show_copilot,
}
# Pages that also work without a dataset.
OTHER_PAGES = {
    "SQL Copilot": show_sql_copilot,
    "Database": show_database,
    "Settings": show_settings,
}

MAX_CATEGORIES_SHOWN = 10
# The oldest version with the options this app uses; see requirements.txt.
MIN_STREAMLIT = (1, 69)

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


TARGET_CHOICES = {
    "date": "Date",
    "currency": "Currency (AED or USD)",
    "number": "Number",
    "percentage": "Percentage",
    "text": "Text (codes and identifiers)",
}
DATE_ORDER_CHOICES = {
    "day_first": "Day first: 03/04/2026 is 3 April",
    "month_first": "Month first: 03/04/2026 is March 4",
}
NUMBER_STYLE_CHOICES = {
    "comma_thousands": "1,234.56 (comma for thousands)",
    "dot_thousands": "1.234,56 (dot for thousands)",
}
DEFAULT_CURRENCY_CHOICES = {
    None: "Report them as not converted",
    "AED": "They are AED",
    "USD": "They are USD",
}
HIGH_FAILURE_SHARE = 0.2

# Everything the user has done to the current dataset. Results are always rebuilt
# from the original data, so clearing these keys restores it completely.
CONVERSION_KEYS = ["conversions", "transform_result", "pending_conversion"]
CLEANING_KEYS = ["cleaning_options", "cleaned_data", "cleaning_report"]


# Streamlit re-runs this whole script on every click. Caching avoids parsing
# the same file again; max_entries and ttl limit how long data stays in memory.
@st.cache_data(max_entries=5, ttl="1h", show_spinner="Reading file...")
def load_file(content: bytes, file_name: str, sheet_name: str | None) -> pd.DataFrame:
    return data_loader.load_file(content, file_name, sheet_name)


@st.cache_data(max_entries=5, ttl="1h", show_spinner="Opening workbook...")
def list_excel_sheets(content: bytes) -> list[str]:
    return data_loader.list_excel_sheets(content)


@st.cache_data(max_entries=5, ttl="1h", show_spinner="Checking column types...")
def detect_column_types(df: pd.DataFrame) -> list[transformer.ColumnDetection]:
    return transformer.detect_column_types(df)


@st.cache_data(max_entries=20, ttl="1h", show_spinner="Checking formats...")
def find_format(
    column: pd.Series, target: transformer.Target
) -> transformer.FormatCheck:
    return transformer.find_format(column, target)


def main() -> None:
    st.set_page_config(
        page_title="AI Business Intelligence Copilot", page_icon="📊", layout="wide"
    )
    apply_theme()
    st.title("AI Business Intelligence Copilot")
    st.caption("Upload a business dataset to check its quality, prepare it and explore it.")
    if not is_streamlit_supported(st.__version__):
        show_environment_help()
        return

    if not require_sign_in():
        return

    pages = [DATA_PAGE, *ANALYSIS_PAGES, *OTHER_PAGES]
    st.session_state["page_names"] = pages
    page = st.sidebar.radio("Go to", pages, key="page")
    try:
        original = load_dataset_from_sidebar()
    except data_loader.DataLoadError as error:
        st.error(str(error))
        return

    if original is None:
        if page in OTHER_PAGES:
            st.header(page)
            OTHER_PAGES[page](None)
        else:
            show_welcome()
        return

    result = st.session_state.get("transform_result")
    cleaned = st.session_state.get("cleaned_data")
    # Order matters: conversions first, then cleaning on top of them.
    converted = original if result is None else result.data
    df = converted if cleaned is None else cleaned

    show_dataset_status(is_converted=result is not None, is_cleaned=cleaned is not None)
    percentages = get_percentage_columns(converted)
    if page != DATA_PAGE:
        st.header(page)
        source = Source(
            st.session_state["dataset_name"],
            df,
            percentages,
            get_data_version(),
            st.session_state.get("cleaning_report", []),
            describe_changes(),
        )
        (ANALYSIS_PAGES | OTHER_PAGES)[page](source)
        return
    show_overview(df)

    preview, quality_tab, conversion, cleaning, analysis, dashboard = st.tabs(
        [
            "Preview",
            "Data quality",
            "Convert types",
            "Clean data",
            "Analytics",
            "Dashboard",
        ],
        key="open_tab",
        on_change="rerun",
    )
    with preview:
        show_preview(df, percentages)
    with quality_tab:
        show_data_quality(df)
        if quality_tab.open:
            show_quality_report(df)
    with conversion:
        show_conversions(original)
    with cleaning:
        show_cleaning(converted)
    with analysis:
        show_numeric_text_warning(original)
        show_analytics(df, percentages)
    # Only calculated while the tab is open, because it reads the whole dataset.
    if dashboard.open:
        with dashboard:
            show_dashboard(
                df,
                percentages,
                data_version=get_data_version(),
                cleaning_report=st.session_state.get("cleaning_report", []),
            )


def show_welcome() -> None:
    """Explain the app while there is no dataset."""
    st.info("Upload a CSV or Excel file in the sidebar to get started.")
    st.write("No file at hand? The sample is an invented shop with two years of sales.")
    st.button("Try the sample data", type="primary", on_click=use_sample_data)
    steps = {
        "1. Check": "See missing values, duplicates and types that need attention.",
        "2. Prepare": "Convert and clean on a copy. Your file never changes.",
        "3. Understand": "Explore KPIs, products, customers and findings.",
    }
    for place, (title, text) in zip(st.columns(3), steps.items()):
        with place.container(border=True):
            st.markdown(f"**{title}**")
            st.write(text)


def use_sample_data() -> None:
    use_stored_dataset(sample_data.SAMPLE_NAME, sample_data.make_sample_data())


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


def get_data_version() -> tuple:
    """Return a value that changes with every new file, conversion or cleaning."""
    state = st.session_state
    return (
        state["dataset_id"],
        tuple(state.get("conversions", {}).values()),
        str(state.get("cleaning_options")),
    )


def describe_changes() -> tuple[str, ...]:
    """Return every conversion and cleaning step in words, in the order applied."""
    result = st.session_state.get("transform_result")
    conversions = [
        f"{report.column} converted to {report.target} ({', '.join(report.new_columns)})"
        for report in (result.reports if result else [])
    ]
    return (*conversions, *st.session_state.get("cleaning_report", []))


def load_dataset_from_sidebar() -> pd.DataFrame | None:
    """Show the upload controls and return the chosen dataset, if any."""
    with st.sidebar:
        st.header("Your data")
        uploaded = st.file_uploader(
            "CSV or Excel file", type=["csv", "xlsx", "xlsm"],
            key=f"upload_{st.session_state.get('uploader_number', 0)}",
        )  # fmt: skip
        st.caption("Files are processed in memory and are not saved to disk.")
        if uploaded is None:
            return load_stored_dataset()

        content = uploaded.getvalue()
        sheet_name = None
        if data_loader.is_excel_file(uploaded.name):
            sheet_name = st.selectbox("Sheet", list_excel_sheets(content))

    # A different file or sheet makes earlier changes out of date.
    name = f"{uploaded.name}, sheet {sheet_name}" if sheet_name else uploaded.name
    set_dataset((uploaded.file_id, sheet_name), name)
    return load_file(content, uploaded.name, sheet_name)


def load_stored_dataset() -> pd.DataFrame | None:
    """Return the sample or a database table, if the user opened one."""
    stored = st.session_state.get("stored_dataset")
    if stored is None:
        restore_original()
        return None
    dataset_id, name, data = stored
    st.caption(f"Using: {name}")
    st.button("Close this dataset", on_click=st.session_state.pop, args=("stored_dataset",))
    set_dataset(("stored", dataset_id), name)
    return data


def set_dataset(dataset_id: tuple, name: str) -> None:
    """Remember which dataset is open; another one discards earlier changes."""
    if st.session_state.get("dataset_id") != dataset_id:
        restore_original()
        st.session_state["dataset_id"] = dataset_id
        write_audit("dataset in use", "upload" if dataset_id[0] != "stored" else "stored data")
    st.session_state["dataset_name"] = name


def get_percentage_columns(converted: pd.DataFrame) -> list[str]:
    """Return the percentage columns, using the names currently shown."""
    result = st.session_state.get("transform_result")
    if result is None:
        return []
    percentages = [
        report.new_columns[0] for report in result.reports if report.target == "percentage"
    ]
    options = st.session_state.get("cleaning_options")
    if options and options.standardize_column_names:
        names = list(converted.columns)
        new_names = dict(zip(names, standardize_names(names)))
        percentages = [new_names[name] for name in percentages]
    return percentages


def percent_config(columns: list[str]) -> dict:
    """Show fractions such as 0.3 as 30% in a table; the data is not changed."""
    return {c: st.column_config.NumberColumn(format="percent") for c in columns}


def restore_original() -> None:
    """Forget all conversions and cleaning, which brings back the uploaded data."""
    for key in CONVERSION_KEYS + CLEANING_KEYS:
        st.session_state.pop(key, None)


def show_dataset_status(is_converted: bool, is_cleaned: bool) -> None:
    # The container is always created, even when empty. Otherwise the banner would
    # shift the tabs below it, and Streamlit would jump back to the first tab.
    banner = st.container()
    changes = [
        name
        for name, active in [("converted", is_converted), ("cleaned", is_cleaned)]
        if active
    ]
    if changes:
        message, button = banner.columns([4, 1], vertical_alignment="center")
        message.success(f"You are viewing the **{' and '.join(changes)}** data.")
        button.button("Back to original", on_click=restore_original, width="stretch")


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


def show_preview(df: pd.DataFrame, percentages: list[str]) -> None:
    if df.empty:
        st.warning("There are no rows left. Go back to the original data.")
        return
    row_count = st.select_slider("Rows to show", options=[10, 25, 50, 100, 500])
    st.dataframe(
        df.head(row_count),
        width="stretch",
        hide_index=True,
        column_config=percent_config(percentages),
    )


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


def show_quality_report(df: pd.DataFrame) -> None:
    """Show problems and the history of changes, and offer both as a file."""
    version = get_data_version()
    if st.session_state.get("quality_report", (None,))[0] != version:
        # Kept until the data changes, because the checks read every value.
        with st.spinner("Checking every column..."):
            issues = quality.find_issues(df)
            made = quality.build_quality_report(
                df, st.session_state["dataset_name"], describe_changes(), issues
            )
            st.session_state["quality_report"] = (version, issues, make_excel(made))
    _, issues, excel = st.session_state["quality_report"]
    st.subheader("Problems to look at")
    if issues.empty:
        st.write("No problems found.")
    else:
        st.dataframe(issues, width="stretch", hide_index=True)
        st.caption("These are hints. Nothing is changed until you do it yourself.")
    st.subheader("Changes since the upload")
    for number, change in enumerate(describe_changes(), 1):
        st.text(f"{number}. {change}")  # st.text: column names may contain Markdown.
    if not describe_changes():
        st.write("None. This is the data as it was loaded.")
    st.download_button(
        "Download quality report", excel, "data_quality_report.xlsx",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )  # fmt: skip


def show_conversions(original: pd.DataFrame) -> None:
    """Let the user preview, apply and undo type conversions."""
    st.caption(
        "Choose a column, preview the result, then apply it. "
        "Nothing changes until you apply, and your file is never changed."
    )
    detections = {d.column: d for d in detect_column_types(original)}

    st.subheader("Detected types")
    st.dataframe(
        pd.DataFrame(
            {
                "Column": [d.column for d in detections.values()],
                "Looks like": [d.detected for d in detections.values()],
                "Match": [d.match_percent for d in detections.values()],
                "Suggestion": [
                    f"Convert to {d.suggested_target}" if d.suggested_target else "None"
                    for d in detections.values()
                ],
                "Notes": [d.note for d in detections.values()],
            }
        ),
        width="stretch",
        hide_index=True,
        column_config={"Match": st.column_config.NumberColumn(format="%.0f%%")},
    )

    st.subheader("Convert a column")
    # Start with the columns that have a suggestion.
    columns = sorted(detections, key=lambda c: detections[c].suggested_target is None)
    column = st.selectbox("Column", columns)
    conversion = choose_conversion(original[column], detections[column])

    if st.button("Preview", type="primary", disabled=conversion is None):
        st.session_state["pending_conversion"] = conversion
    # Changing any setting hides the old preview, so what is applied is always
    # exactly what was previewed.
    if conversion and st.session_state.get("pending_conversion") == conversion:
        show_conversion_preview(original, conversion)

    show_applied_conversions(original)


def choose_conversion(
    series: pd.Series, detection: transformer.ColumnDetection
) -> transformer.ColumnConversion | None:
    """Show the settings for one column; return None until they are complete."""
    if detection.detected in ("Date", "Empty", "True/False") and (
        detection.suggested_target is None
    ):
        st.info("This column does not need a conversion.")
        return None

    is_number = pd.api.types.is_numeric_dtype(series)
    targets = ["text", "currency"] if is_number else list(TARGET_CHOICES)
    suggested = detection.suggested_target
    # The dataset is part of each key, so a new file never inherits old choices.
    key = f"{st.session_state['dataset_id']}-{detection.column}"
    target = st.selectbox(
        "Convert to",
        targets,
        index=targets.index(suggested) if suggested else None,
        format_func=TARGET_CHOICES.get,
        placeholder="Choose a type",
        key=f"{key}-target",
    )
    if target is None:
        return None
    if target == "text":
        st.caption("Text keeps every character and is never added up or averaged.")
        return transformer.ColumnConversion(detection.column, target)

    check = find_format(series, target)
    if check.note:
        st.warning(f"{check.note}. The app will not guess.")

    if target == "date":
        order = choose_format("Date order", DATE_ORDER_CHOICES, check, f"{key}-order")
        if order is None:
            return None
        return transformer.ColumnConversion(detection.column, target, date_order=order)

    style = choose_format(
        "Number style", NUMBER_STYLE_CHOICES, check, f"{key}-{target}-style"
    )
    default_currency = None
    if target == "currency":
        default_currency = st.selectbox(
            "Amounts without a currency",
            list(DEFAULT_CURRENCY_CHOICES),
            format_func=DEFAULT_CURRENCY_CHOICES.get,
            key=f"{key}-currency",
        )
        st.caption(
            "A plain $ is read as USD. Each currency gets its own column, "
            "and no exchange rates are applied."
        )
    elif target == "percentage":
        st.caption("12.5% is stored as 0.125, as in Excel, and displayed as 12.5%.")
    if style is None:
        return None
    return transformer.ColumnConversion(
        detection.column, target, number_style=style, default_currency=default_currency
    )


def choose_format(
    label: str, choices: dict[str, str], check: transformer.FormatCheck, key: str
) -> str | None:
    """Ask for a format; nothing is preselected when the data is ambiguous."""
    options = list(choices)
    return st.radio(
        label,
        options,
        index=None if check.needs_choice else options.index(check.choice),
        format_func=choices.get,
        key=key,
    )


def show_conversion_preview(
    original: pd.DataFrame, conversion: transformer.ColumnConversion
) -> None:
    try:
        result = transformer.apply_conversions(original, [conversion])
    except transformer.TransformError as error:
        st.error(str(error))
        return

    report = result.reports[0]
    converted, blank, failed = st.columns(3)
    converted.metric("Will be converted", f"{report.converted:,}")
    blank.metric("Blank, left as they are", f"{report.blank:,}")
    failed.metric("Cannot be converted", f"{report.failed:,}")

    if report.failed > HIGH_FAILURE_SHARE * (report.converted + report.failed):
        st.warning("Many values cannot be converted. Check the chosen type and format.")
    if report.failed:
        st.caption(
            f"The original text stays available in '{report.new_columns[-1]}'."
        )

    filled = original[conversion.column].notna()
    before = original.loc[filled, [conversion.column]].head(10).astype(str)
    after = result.data.loc[before.index, list(report.new_columns)]
    st.write("**Before and after** (first 10 filled rows)")
    st.dataframe(
        pd.concat([before.add_prefix("Before: "), after.add_prefix("After: ")], axis=1),
        width="stretch",
        hide_index=True,
        column_config=percent_config(
            [f"After: {report.new_columns[0]}"] if report.target == "percentage" else []
        ),
    )
    show_failures(result.failures, key="preview")

    apply, cancel, _ = st.columns([1, 1, 3])
    if apply.button("Apply conversion", type="primary", width="stretch"):
        conversions = st.session_state.get("conversions", {})
        set_conversions(original, conversions | {conversion.column: conversion})
        st.rerun()
    if cancel.button("Cancel", width="stretch"):
        st.session_state.pop("pending_conversion")
        st.rerun()


def show_failures(failures: pd.DataFrame, key: str) -> None:
    if failures.empty:
        return
    st.write(f"**Values that were not converted** ({len(failures):,})")
    if len(failures) > 100:
        st.caption("Showing the first 100. Download the list to see all of them.")
    st.dataframe(failures.head(100), width="stretch", hide_index=True)
    st.download_button(
        "Download this list",
        data=to_csv_bytes(failures),
        file_name="unconverted_values.csv",
        mime="text/csv",
        key=f"{key}-failures",
    )


def show_applied_conversions(original: pd.DataFrame) -> None:
    result = st.session_state.get("transform_result")
    if result is None:
        return

    st.subheader("Applied conversions")
    for report in result.reports:
        text, button = st.columns([4, 1], vertical_alignment="center")
        # st.text: column names may contain Markdown.
        text.text(
            f"{report.column} → {report.target} ({', '.join(report.new_columns)}): "
            f"{report.converted:,} converted, {report.blank:,} blank, "
            f"{report.failed:,} not converted"
        )
        if button.button("Undo", key=f"undo-{report.column}", width="stretch"):
            remaining = dict(st.session_state["conversions"])
            del remaining[report.column]
            set_conversions(original, remaining)
            st.rerun()
    if "cleaned_data" in st.session_state:
        st.caption("Your cleaning steps were applied again on top of the conversions.")

    show_failures(result.failures, key="applied")
    st.download_button(
        "Download converted CSV",
        data=to_csv_bytes(result.data),
        file_name="converted_data.csv",
        mime="text/csv",
    )


def set_conversions(
    original: pd.DataFrame, conversions: dict[str, transformer.ColumnConversion]
) -> None:
    """Rebuild the data from the original, then repeat any active cleaning."""
    for key in CONVERSION_KEYS:
        st.session_state.pop(key, None)
    data = original
    if conversions:
        result = transformer.apply_conversions(original, list(conversions.values()))
        st.session_state["conversions"] = conversions
        st.session_state["transform_result"] = result
        data = result.data
    if "cleaning_options" in st.session_state:
        run_cleaning(data, st.session_state["cleaning_options"])


def run_cleaning(df: pd.DataFrame, options: CleaningOptions) -> None:
    result = st.session_state.get("transform_result")
    options = replace(options, expected_gaps=result.split_columns if result else ())
    cleaned, report = clean_data(df, options)
    st.session_state["cleaning_options"] = options
    st.session_state["cleaned_data"] = cleaned
    st.session_state["cleaning_report"] = report


def to_csv_bytes(df: pd.DataFrame) -> bytes:
    # utf-8-sig lets Excel display accented characters correctly.
    return df.to_csv(index=False).encode("utf-8-sig")


def show_cleaning(converted: pd.DataFrame) -> None:
    st.caption(
        "Cleaning starts from the original data plus any type conversions. "
        "Your file is not changed."
    )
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
        run_cleaning(converted, options)
        st.rerun()  # Redraw the page so every tab uses the cleaned data.

    if "cleaned_data" in st.session_state:
        st.subheader("What changed")
        for change in st.session_state["cleaning_report"] or ["Nothing needed cleaning."]:
            st.text(f"• {change}")  # st.text: column names may contain Markdown.
        st.download_button(
            "Download cleaned CSV",
            data=to_csv_bytes(st.session_state["cleaned_data"]),
            file_name="cleaned_data.csv",
            mime="text/csv",
        )


def quote_name(name: str) -> str:
    """Backticks stop Markdown in a column name from being interpreted."""
    return f"`{name.replace('`', chr(39))}`"


def show_numeric_text_warning(original: pd.DataFrame) -> None:
    """Name the columns that look numeric but are left out because they are text."""
    converted = st.session_state.get("conversions", {})
    columns = [
        detection.column
        for detection in detect_column_types(original)
        # Any conversion counts as a decision, including "keep it as text".
        if detection.is_numeric_text and detection.column not in converted
    ]
    if columns:
        names = ", ".join(quote_name(name) for name in columns)
        st.warning(
            f"These columns look numeric but are stored as text: {names}. "
            "They are not included in the numerical analytics below. To include "
            "them, convert them in the **Convert types** tab. If a column is really "
            "a code, convert it to Text there to hide this message."
        )


def show_analytics(df: pd.DataFrame, percentages: list[str]) -> None:
    df = df.drop(columns=choose_left_out_ids(df))
    numeric_columns = analytics.get_numeric_columns(df)
    if not numeric_columns:
        st.info("This dataset has no numeric columns to analyse.")
        return

    st.subheader("Descriptive statistics")
    show_numeric_summary(analytics.get_numeric_summary(df), percentages)

    st.subheader("Distribution")
    column = st.selectbox("Numeric column", numeric_columns)
    values = choose_histogram_values(df[column], column in percentages)
    histogram = px.histogram(
        values, x=column, nbins=30, color_discrete_sequence=[CHART_COLOR]
    )
    histogram.update_layout(yaxis_title="Rows", bargap=0.05)
    if column in percentages:
        histogram.update_xaxes(tickformat=PERCENT_FORMAT, hoverformat=PERCENT_FORMAT)
    st.plotly_chart(style_chart(histogram), width="stretch")

    st.subheader("Compare categories")
    category_columns = analytics.get_category_columns(df)
    if not category_columns:
        st.info("No column with 50 or fewer distinct values is available to group by.")
        return
    show_category_chart(df, category_columns, numeric_columns, percentages)


def choose_left_out_ids(df: pd.DataFrame) -> list[str]:
    """Return the numeric ID columns to leave out; the user can include any of them."""
    ids = column_roles.get_id_columns(df)
    if not ids:
        return []
    included = st.multiselect(
        "Include columns that look like identifiers",
        ids,
        placeholder="None included",
        help="Their names suggest IDs, and adding up IDs has no meaning. Include a "
        "column if it holds real numbers, such as sales in a column called Mobile.",
        # The dataset is part of the key, so a new file starts with none included.
        key=f"{st.session_state['dataset_id']}-included-ids",
    )
    left_out = [name for name in ids if name not in included]
    if left_out:
        names = ", ".join(quote_name(name) for name in left_out)
        st.caption(f"Left out because they look like identifiers: {names}.")
    return left_out


def choose_histogram_values(series: pd.Series, is_percentage: bool) -> pd.DataFrame:
    """Leave out extreme values that would squeeze all others into one bar."""
    limits = analytics.get_typical_range(series)
    if limits is None or st.toggle("Include extreme values"):
        return series.to_frame()
    typical = series[series.between(*limits)]
    low, high = (f"{v:.1%}" if is_percentage else f"{v:,.10g}" for v in limits)
    st.caption(
        f"Showing values from {low} to {high}. {series.count() - len(typical):,} of "
        f"{series.count():,} values are outside this range; the statistics above "
        "include them."
    )
    return typical.to_frame()


def show_numeric_summary(summary: pd.DataFrame, percentages: list[str]) -> None:
    """Show the statistics, with percentage columns in their own table."""
    is_percentage = summary["Column"].isin(percentages)
    if not is_percentage.all():
        st.dataframe(summary[~is_percentage], width="stretch", hide_index=True)
    if is_percentage.any():
        st.write("**Percentage columns**")
        statistics = [c for c in summary.columns if c not in ("Column", "Count")]
        st.dataframe(
            summary[is_percentage],
            width="stretch",
            hide_index=True,
            column_config=percent_config(statistics),
        )


def show_category_chart(
    df: pd.DataFrame,
    category_columns: list[str],
    numeric_columns: list[str],
    percentages: list[str],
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
        labels={"value": value_title, "category": category},
        color_discrete_sequence=[CHART_COLOR],
    )
    # Counting the values of a percentage column gives a normal number.
    is_percentage = metric in percentages and AGGREGATION_CHOICES[label] != "count"
    chart.update_traces(texttemplate=get_label_formats(top["value"], is_percentage))
    if is_percentage:
        chart.update_xaxes(tickformat=PERCENT_FORMAT, hoverformat=PERCENT_FORMAT)
    # "category" keeps labels such as "2024" from being treated as numbers;
    # "reversed" puts the largest bar at the top.
    chart.update_yaxes(type="category", autorange="reversed")
    st.plotly_chart(style_chart(chart), width="stretch")


main()
