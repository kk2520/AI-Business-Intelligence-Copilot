"""Basic, transparent data cleaning.

Two rules guide this module:
1. The DataFrame passed in is never changed; a cleaned copy is returned.
2. Every change is reported, so users can see what happened to their data.
"""

import re
from dataclasses import dataclass
from typing import Literal

import pandas as pd
from pandas.api import types

from src.data_loader import make_unique_names

MissingStrategy = Literal["keep", "drop_rows", "fill"]


@dataclass
class CleaningOptions:
    """The cleaning steps to apply."""

    standardize_column_names: bool = True
    trim_text: bool = True
    remove_empty: bool = True
    remove_duplicates: bool = True
    # Filling or dropping values changes totals and averages, so it is opt-in.
    missing_values: MissingStrategy = "keep"
    # Columns whose gaps are expected, such as Price_AED next to Price_USD.
    # Filling them would invent money; dropping them would remove valid rows.
    expected_gaps: tuple[str, ...] = ()


def clean_data(
    df: pd.DataFrame, options: CleaningOptions
) -> tuple[pd.DataFrame, list[str]]:
    """Return a cleaned copy of the data and a list describing each change."""
    cleaned = df.copy()
    report: list[str] = []
    expected_gaps = [name in options.expected_gaps for name in cleaned.columns]

    if options.standardize_column_names:
        cleaned = _standardize_column_names(cleaned, report)
    # Look the names up again, because the step above may have changed them.
    skip = cleaned.columns[expected_gaps].tolist()
    # Trimming comes before the other steps: it can reveal blanks and duplicates.
    if options.trim_text:
        cleaned = _trim_text(cleaned, report)
    if options.remove_empty:
        cleaned = _remove_empty(cleaned, report)
    if options.remove_duplicates:
        cleaned = _remove_duplicates(cleaned, report)
    if options.missing_values == "drop_rows":
        cleaned = _drop_incomplete_rows(cleaned, report, skip)
    elif options.missing_values == "fill":
        cleaned = _fill_missing(cleaned, report, skip)
    if skip and options.missing_values != "keep":
        report.append(f"Kept the expected gaps in {', '.join(skip)}.")

    return cleaned.reset_index(drop=True), report


def standardize_names(names: list[str]) -> list[str]:
    """Turn names like 'Total Sales ($)' into 'total_sales', keeping them unique."""
    return make_unique_names(
        [re.sub(r"\W+", "_", str(name)).strip("_").lower() or "column" for name in names]
    )


def _standardize_column_names(df: pd.DataFrame, report: list[str]) -> pd.DataFrame:
    new_names = standardize_names(list(df.columns))
    renamed = sum(old != new for old, new in zip(df.columns, new_names))
    if renamed:
        report.append(f"Standardized {renamed} column name(s).")
    return df.set_axis(new_names, axis="columns")


def _trim_text(df: pd.DataFrame, report: list[str]) -> pd.DataFrame:
    """Strip spaces around text and treat blank text as missing."""

    def trim(value):
        # Excel columns can mix text with numbers or dates; only touch text.
        if isinstance(value, str):
            return value.strip() or None
        return value

    changed_cells = 0
    for column in df.columns:
        if _is_text_column(df[column]):
            trimmed = df[column].map(trim)
            both_missing = df[column].isna() & trimmed.isna()
            changed_cells += int(((df[column] != trimmed) & ~both_missing).sum())
            df[column] = trimmed
    if changed_cells:
        report.append(f"Trimmed spaces in {changed_cells:,} text cell(s).")
    return df


def _remove_empty(df: pd.DataFrame, report: list[str]) -> pd.DataFrame:
    result = df.dropna(axis="index", how="all").dropna(axis="columns", how="all")
    rows_removed = len(df) - len(result)
    columns_removed = df.shape[1] - result.shape[1]
    if rows_removed:
        report.append(f"Removed {rows_removed:,} completely empty row(s).")
    if columns_removed:
        report.append(f"Removed {columns_removed} completely empty column(s).")
    return result


def _remove_duplicates(df: pd.DataFrame, report: list[str]) -> pd.DataFrame:
    result = df.drop_duplicates()
    removed = len(df) - len(result)
    if removed:
        report.append(f"Removed {removed:,} duplicate row(s).")
    return result


def _drop_incomplete_rows(
    df: pd.DataFrame, report: list[str], skip: list[str]
) -> pd.DataFrame:
    result = df.dropna(subset=[name for name in df.columns if name not in skip])
    removed = len(df) - len(result)
    if removed:
        report.append(f"Removed {removed:,} row(s) with missing values.")
    return result


def _fill_missing(
    df: pd.DataFrame, report: list[str], skip: list[str]
) -> pd.DataFrame:
    """Fill numbers with the column median and text with 'Unknown'."""
    df = df.copy()
    for column in df.columns:
        missing = int(df[column].isna().sum())
        if missing == 0 or column in skip:
            continue

        fill_value = None
        if types.is_numeric_dtype(df[column]) and not types.is_bool_dtype(df[column]):
            fill_value = df[column].median()
        elif types.infer_dtype(df[column], skipna=True) == "string":
            fill_value = "Unknown"

        if fill_value is None or pd.isna(fill_value):
            # There is no honest default for dates, booleans or mixed columns.
            report.append(f"Left {missing:,} missing value(s) in '{column}' unfilled.")
        else:
            df[column] = df[column].fillna(fill_value)
            shown = fill_value if fill_value == "Unknown" else round(fill_value, 4)
            report.append(
                f"Filled {missing:,} missing value(s) in '{column}' with {shown}."
            )
    return df


def _is_text_column(series: pd.Series) -> bool:
    return types.is_object_dtype(series) or types.is_string_dtype(series)
