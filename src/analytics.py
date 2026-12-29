"""Analytics engine: data quality checks and descriptive statistics.

These functions take a DataFrame and return numbers or tables. They know
nothing about Streamlit or Claude, so they are easy to test and reuse.
"""

from dataclasses import dataclass
from typing import Literal

import numpy as np
import pandas as pd

Aggregation = Literal["sum", "mean", "median", "count"]

MISSING_LABEL = "(missing)"


@dataclass
class DatasetOverview:
    """Headline facts about a dataset."""

    rows: int
    columns: int
    missing_cells: int
    missing_percent: float
    duplicate_rows: int


def get_overview(df: pd.DataFrame) -> DatasetOverview:
    """Return dataset dimensions, missing cells and duplicate rows."""
    missing_cells = int(df.isna().sum().sum())
    return DatasetOverview(
        rows=df.shape[0],
        columns=df.shape[1],
        missing_cells=missing_cells,
        missing_percent=100 * missing_cells / df.size if df.size else 0.0,
        duplicate_rows=int(df.duplicated().sum()),
    )


def get_column_profile(df: pd.DataFrame) -> pd.DataFrame:
    """Return one row per column: data type, missing values, unique values."""
    return pd.DataFrame(
        {
            "Column": [str(name) for name in df.columns],
            "Data type": [str(dtype) for dtype in df.dtypes],
            "Missing": df.isna().sum().to_numpy(),
            "Missing %": (df.isna().mean() * 100).to_numpy(),
            "Unique values": df.nunique().to_numpy(),
        }
    )


def get_numeric_columns(df: pd.DataFrame) -> list[str]:
    """Return numeric columns that contain at least one value."""
    numeric = df.select_dtypes(include=np.number)
    return numeric.columns[numeric.notna().any()].tolist()


def get_category_columns(df: pd.DataFrame, max_unique: int = 50) -> list[str]:
    """Return non-numeric columns with few enough values to group by."""
    others = df.select_dtypes(exclude=np.number)
    unique_counts = others.nunique()
    return unique_counts[unique_counts.between(1, max_unique)].index.tolist()


def get_numeric_summary(df: pd.DataFrame) -> pd.DataFrame:
    """Return descriptive statistics for every numeric column."""
    columns = get_numeric_columns(df)
    if not columns:
        return pd.DataFrame()

    summary = df[columns].agg(["count", "sum", "mean", "median", "std", "min", "max"]).T
    summary.columns = ["Count", "Sum", "Mean", "Median", "Std dev", "Min", "Max"]
    return summary.rename_axis("Column").reset_index()


def get_typical_range(series: pd.Series) -> tuple[float, float] | None:
    """Return the range of the middle 99% of values if outliers hide the rest.

    None means that a chart of all values is readable: the full range is at most
    three times as wide as the typical range. With 200 values or fewer, nothing is
    ever treated as an outlier.
    """
    values = series.dropna()
    if values.empty:
        return None
    low = values.quantile(0.005, interpolation="lower")
    high = values.quantile(0.995, interpolation="higher")
    full_width = values.max() - values.min()
    if low == high or full_width <= 3 * (high - low):
        return None
    return float(low), float(high)


def aggregate_by_category(
    df: pd.DataFrame, category: str, metric: str, aggregation: Aggregation
) -> pd.DataFrame:
    """Aggregate a numeric metric per category, largest value first.

    Rows without a category are grouped under '(missing)' so that totals still
    match the full dataset.
    """
    labels = df[category].astype(object).where(df[category].notna(), MISSING_LABEL)
    groups = df[metric].groupby(labels.astype(str))
    # Without min_count, Pandas reports the sum of only-missing values as 0.
    values = groups.sum(min_count=1) if aggregation == "sum" else groups.agg(aggregation)
    return (
        values.dropna()
        .sort_values(ascending=False)
        .rename("value")
        .rename_axis("category")
        .reset_index()
    )
