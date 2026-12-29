"""The open dataset: loading it, and everything the user has changed.

Results are always rebuilt from the original data: conversions first, then cleaning.
"""

from dataclasses import dataclass, replace

import pandas as pd
import streamlit as st

from dashboard.auth_view import write_audit
from dashboard.selection import Source, use_stored_dataset
from src import data_loader, sample_data, transformer
from src.data_cleaner import CleaningOptions, clean_data, standardize_names

# Everything the user has done to the current dataset. Clearing these keys restores the
# original data completely.
CONVERSION_KEYS = ["conversions", "transform_result", "pending_conversion"]
CLEANING_KEYS = ["cleaning_options", "cleaned_data", "cleaning_report"]


@dataclass(frozen=True)
class OpenData:
    """The open dataset in its three stages."""

    original: pd.DataFrame
    converted: pd.DataFrame  # After type conversions
    source: Source  # After conversions and cleaning; what all pages analyse


# Streamlit re-runs the whole script on every click. Caching avoids parsing the same
# file again; max_entries and ttl limit how long data stays in memory.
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


def keep_upload(key: str) -> None:
    """Remember a new upload, because the upload field empties when the page changes.

    Removing the file from the field closes the dataset.
    """
    uploaded = st.session_state[key]
    if uploaded is None:
        close_dataset()
        return
    st.session_state["upload"] = (uploaded.file_id, uploaded.name, uploaded.getvalue())
    st.session_state.pop("stored_dataset", None)
    st.session_state["go_to"] = "Upload"  # Shows what was found in the file.


def use_sample_data() -> None:
    use_stored_dataset(sample_data.SAMPLE_NAME, sample_data.make_sample_data())
    st.session_state["go_to"] = "Overview"


def close_dataset() -> None:
    for key in ("upload", "stored_dataset", "open_file", "prepared_data", "page_results"):
        st.session_state.pop(key, None)
    # A new key empties the upload field.
    st.session_state["uploader_number"] = st.session_state.get("uploader_number", 0) + 1


def get_sheet_key(file_id: str) -> str:
    return f"sheet-{file_id}"


def open_dataset() -> OpenData | None:
    """Return the open dataset with all changes, or None.

    Raises:
        DataLoadError: If the uploaded file cannot be read.
    """
    original = load_original()
    if original is None:
        restore_original()
        return None
    state = st.session_state
    result, cleaned = state.get("transform_result"), state.get("cleaned_data")
    # Order matters: conversions first, then cleaning on top of them.
    converted = original if result is None else result.data
    source = Source(
        state["dataset_name"],
        converted if cleaned is None else cleaned,
        get_percentage_columns(converted),
        get_data_version(),
        state.get("cleaning_report", []),
        describe_changes(),
    )
    return OpenData(original, converted, source)


def load_original() -> pd.DataFrame | None:
    """Return the uploaded file, the sample or a stored table without any changes."""
    state = st.session_state
    if "stored_dataset" in state:  # Opening one of these replaces an upload.
        number, name, data = state["stored_dataset"]
        set_dataset(("stored", number), name)
        return data
    if "upload" not in state:
        return None
    file_id, file_name, content = state["upload"]
    sheet = None
    if data_loader.is_excel_file(file_name):
        sheets = list_excel_sheets(content)
        sheet = state.get(get_sheet_key(file_id)) or sheets[0]
    if state.get("open_file", (None,))[0] != (file_id, sheet):
        state["open_file"] = ((file_id, sheet), load_file(content, file_name, sheet))
    # A different file or sheet makes earlier changes out of date.
    set_dataset((file_id, sheet), f"{file_name}, sheet {sheet}" if sheet else file_name)
    return state["open_file"][1]


def set_dataset(dataset_id: tuple, name: str) -> None:
    """Remember which dataset is open; another one discards earlier changes."""
    if st.session_state.get("dataset_id") != dataset_id:
        restore_original()
        st.session_state["dataset_id"] = dataset_id
        write_audit("dataset in use", "upload" if dataset_id[0] != "stored" else "stored data")
    st.session_state["dataset_name"] = name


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


def restore_original() -> None:
    """Forget all conversions and cleaning, which brings back the uploaded data."""
    for key in CONVERSION_KEYS + CLEANING_KEYS:
        st.session_state.pop(key, None)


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
