"""The data pages: upload, data quality and cleaning."""

import pandas as pd
import streamlit as st

from dashboard.datasets import (
    OpenData, close_dataset, describe_changes, detect_column_types, find_format,
    get_data_version, get_sheet_key, keep_upload, list_excel_sheets, restore_original,
    run_cleaning, set_conversions, use_sample_data,
)  # fmt: skip
from dashboard.kpi_view import escape
from dashboard.navigation import go_to
from src import analytics, data_loader, quality, transformer
from src.app_mode import is_public_demo
from src.data_cleaner import CleaningOptions
from src.report_excel import make_excel

MISSING_VALUE_CHOICES = {
    "Keep them": "keep",
    "Remove rows that have any": "drop_rows",
    "Fill (numbers: median, text: 'Unknown')": "fill",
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


# --------------------------------------------------------------------------
# Upload
# --------------------------------------------------------------------------


def show_uploader() -> None:
    key = f"upload_{st.session_state.get('uploader_number', 0)}"
    st.file_uploader(
        "CSV or Excel file", type=["csv", "xlsx", "xlsm"], key=key,
        on_change=keep_upload, args=(key,),
    )  # fmt: skip
    st.caption("Files are processed in memory and are not saved to disk.")
    if is_public_demo():
        st.warning(
            "This public demo runs on a server of Streamlit in the United States. Please do not "
            "upload confidential or personal data."
        )


def show_welcome() -> None:
    """Explain the app while there is no dataset."""
    st.info("Upload a CSV or Excel file to get started.")
    left, right = st.columns([3, 2])
    with left.container(key="card_upload", height="stretch"):
        show_uploader()
    with right.container(key="card_sample", height="stretch"):
        st.write("**No file at hand?**")
        st.write("The sample is an invented shop with two years of sales.")
        st.button("Try the sample data", type="primary", on_click=use_sample_data)
    steps = {
        "1. Check": "See missing values, duplicates and types that need attention.",
        "2. Prepare": "Convert and clean on a copy. Your file never changes.",
        "3. Understand": "Explore KPIs, products, customers and findings.",
    }
    for number, (place, (title, text)) in enumerate(zip(st.columns(3), steps.items())):
        with place.container(key=f"card_step_{number}", height="stretch"):
            st.markdown(f"**{title}**")
            st.write(text)


def show_upload(data: OpenData | None) -> None:
    """The Upload page: the open dataset, its first rows and the next steps."""
    if data is None:
        show_welcome()
        return
    source = data.source
    show_dataset_status()
    with st.container(key="card_open_dataset"):
        text, close = st.columns([4, 1], vertical_alignment="center")
        text.write(f"Using: **{escape(source.name)}**")
        close.button("Close this dataset", on_click=close_dataset, width="stretch")
        choose_sheet()
    show_overview(source.data)
    show_next_steps()
    with st.container(key="card_first_rows"):
        st.subheader("First rows")
        show_preview(source.data, source.percentages)
    with st.expander("Open another file"):
        show_uploader()
        st.button("Try the sample data", on_click=use_sample_data)


def choose_sheet() -> None:
    """Let the user switch the sheet of an uploaded Excel file."""
    if "upload" in st.session_state and "stored_dataset" not in st.session_state:
        file_id, name, content = st.session_state["upload"]
        if data_loader.is_excel_file(name):
            st.selectbox("Sheet", list_excel_sheets(content), key=get_sheet_key(file_id),
                         persist_state="session")  # fmt: skip


def show_next_steps() -> None:
    check, prepare, explore = st.columns(3)
    if check.button("Check data quality", icon=":material/fact_check:", width="stretch"):
        go_to("Data Quality")
    if prepare.button("Convert or clean", icon=":material/cleaning_services:", width="stretch"):
        go_to("Cleaning")
    if explore.button("Open the overview", icon=":material/space_dashboard:", type="primary",
                      width="stretch"):  # fmt: skip
        go_to("Overview")


def show_quality(data: OpenData) -> None:
    show_dataset_status()
    show_overview(data.source.data)
    show_quality_report(data.source.data)
    show_data_quality(data.source.data)


def show_preparation(data: OpenData) -> None:
    """The Cleaning page: type conversions and cleaning."""
    show_dataset_status()
    show_overview(data.source.data)
    conversion, cleaning = st.tabs(["Convert types", "Clean data"], key="cleaning_tab",
                                   on_change="rerun")  # fmt: skip
    with conversion:
        show_conversions(data.original)
    with cleaning:
        show_cleaning(data.converted)


def show_dataset_status() -> None:
    """Say whether the data was changed, and offer the way back."""
    # The container is always created, even when empty. Otherwise the banner would
    # shift the tabs below it, and Streamlit would jump back to the first tab.
    banner = st.container()
    changes = [
        name
        for name, active in [
            ("converted", "transform_result" in st.session_state),
            ("cleaned", "cleaned_data" in st.session_state),
        ]
        if active
    ]
    if changes:
        message, button = banner.columns([4, 1], vertical_alignment="center")
        message.success(f"You are viewing the **{' and '.join(changes)}** data.")
        button.button("Back to original", on_click=restore_original, width="stretch")


def show_overview(df: pd.DataFrame) -> None:
    overview = analytics.get_overview(df)
    rows, columns, missing, duplicates = st.container(key="cards_dataset").columns(4)
    rows.metric("Rows", f"{overview.rows:,}", border=True)
    columns.metric("Columns", f"{overview.columns:,}", border=True)
    missing.metric(
        "Missing cells",
        f"{overview.missing_cells:,}",
        border=True,
        help=f"{overview.missing_percent:.1f}% of all cells",
    )
    duplicates.metric(
        "Duplicate rows",
        f"{overview.duplicate_rows:,}",
        border=True,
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


def percent_config(columns: list[str]) -> dict:
    """Show fractions such as 0.3 as 30% in a table; the data is not changed."""
    return {c: st.column_config.NumberColumn(format="percent") for c in columns}


# --------------------------------------------------------------------------
# Data quality
# --------------------------------------------------------------------------


def show_data_quality(df: pd.DataFrame) -> None:
    with st.container(key="card_columns"):
        st.subheader("Columns")
        st.dataframe(
            analytics.get_column_profile(df),
            width="stretch",
            hide_index=True,
            column_config={
                "Missing %": st.column_config.ProgressColumn(
                    format="%.1f%%", min_value=0, max_value=100
                )
            },
        )
    with st.container(key="card_duplicates"):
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
    with st.container(key="card_issues"):
        st.subheader("Problems to look at")
        if issues.empty:
            st.write("No problems found.")
        else:
            st.dataframe(issues, width="stretch", hide_index=True)
            st.caption("These are hints. Nothing is changed until you do it yourself.")
            if st.button("Go to Cleaning", icon=":material/cleaning_services:"):
                go_to("Cleaning")
    with st.container(key="card_changes"):
        st.subheader("Changes since the upload")
        for number, change in enumerate(describe_changes(), 1):
            st.text(f"{number}. {change}")  # st.text: column names may contain Markdown.
        if not describe_changes():
            st.write("None. This is the data as it was loaded.")
        st.download_button(
            "Download quality report", excel, "data_quality_report.xlsx",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )  # fmt: skip


# --------------------------------------------------------------------------
# Type conversions
# --------------------------------------------------------------------------


def show_conversions(original: pd.DataFrame) -> None:
    """Let the user preview, apply and undo type conversions."""
    st.caption(
        "Choose a column, preview the result, then apply it. "
        "Nothing changes until you apply, and your file is never changed."
    )
    detections = {d.column: d for d in detect_column_types(original)}

    with st.container(key="card_detected"):
        st.subheader("Detected types")
        show_detected_types(detections)
    with st.container(key="card_convert"):
        st.subheader("Convert a column")
        show_conversion_form(original, detections)
    # Always present, so that applying a conversion does not move other elements.
    with st.container(key="applied_conversions"):
        show_applied_conversions(original)


def show_detected_types(detections: dict[str, transformer.ColumnDetection]) -> None:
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


def show_conversion_form(
    original: pd.DataFrame, detections: dict[str, transformer.ColumnDetection]
) -> None:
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
    converted.metric("Will be converted", f"{report.converted:,}", border=True)
    blank.metric("Blank, left as they are", f"{report.blank:,}", border=True)
    failed.metric("Cannot be converted", f"{report.failed:,}", border=True)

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

    with st.container(key="card_applied"):
        st.subheader("Applied conversions")
        list_applied_conversions(original, result)


def list_applied_conversions(
    original: pd.DataFrame, result: transformer.TransformResult
) -> None:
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


def to_csv_bytes(df: pd.DataFrame) -> bytes:
    # utf-8-sig lets Excel display accented characters correctly.
    return df.to_csv(index=False).encode("utf-8-sig")


# --------------------------------------------------------------------------
# Cleaning
# --------------------------------------------------------------------------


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
        with st.container(key="card_cleaned"):
            st.subheader("What changed")
            for change in st.session_state["cleaning_report"] or ["Nothing needed cleaning."]:
                st.text(f"• {change}")  # st.text: column names may contain Markdown.
            st.download_button(
                "Download cleaned CSV",
                data=to_csv_bytes(st.session_state["cleaned_data"]),
                file_name="cleaned_data.csv",
                mime="text/csv",
            )
