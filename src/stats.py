"""Descriptive statistics and correlations of the numeric columns."""

import numpy as np
import pandas as pd

from src.column_roles import get_id_columns

MIN_PAIRS = 10  # Correlations of fewer rows are mostly chance.


def get_numeric_columns(df: pd.DataFrame) -> list[str]:
    """Return number columns that measure something, so without IDs."""
    ids = set(get_id_columns(df))
    return [
        c for c in df.columns
        if pd.api.types.is_numeric_dtype(df[c]) and not pd.api.types.is_bool_dtype(df[c])
        and c not in ids
    ]  # fmt: skip


def describe_numbers(df: pd.DataFrame) -> pd.DataFrame:
    """Return centre, spread and shape of every numeric column.

    Outliers are values more than 1.5 x IQR outside the quartiles (Tukey's rule).
    """
    rows = []
    for column in get_numeric_columns(df):
        values = df[column].dropna().astype("float64")
        values = values[np.isfinite(values)]
        if values.empty:
            continue
        low, median, high = values.quantile([0.25, 0.5, 0.75])
        reach = 1.5 * (high - low)
        outliers = int(((values < low - reach) | (values > high + reach)).sum())
        skew = float(values.skew()) if len(values) > 2 and values.nunique() > 1 else 0.0
        rows.append(
            {"column": column, "values": len(values), "mean": values.mean(), "median": median,
             "deviation": values.std() if len(values) > 1 else 0.0, "minimum": values.min(),
             "quartile_1": low, "quartile_3": high, "maximum": values.max(),
             "outliers": outliers, "shape": _describe_shape(skew)}
        )  # fmt: skip
    return pd.DataFrame(rows)


def _describe_shape(skew: float) -> str:
    if abs(skew) < 0.5:
        return "Roughly even"
    side = "high" if skew > 0 else "low"
    return f"{'Very uneven' if abs(skew) > 2 else 'Uneven'}: a few very {side} values"


def calculate_correlations(df: pd.DataFrame) -> pd.DataFrame:
    """Return the rank correlation (Spearman) of every pair of columns.

    Ranks suit business data better than the usual (Pearson) correlation, because one
    huge order cannot create or hide a relationship.
    """
    columns = get_numeric_columns(df)
    # Whole ranks per column would be wrong with gaps, so Pandas handles each pair.
    sample = df[columns] if len(df) <= 100_000 else df[columns].sample(100_000, random_state=0)
    matrix = sample.astype("float64").corr("spearman", min_periods=MIN_PAIRS)
    rows = []
    for i, first in enumerate(columns):
        for second in columns[i + 1 :]:
            value = matrix.loc[first, second]
            if not np.isnan(value):
                rows.append((first, second, value, _describe_strength(value)))
    table = pd.DataFrame(rows, columns=["first", "second", "correlation", "meaning"])
    order = table["correlation"].abs().sort_values(ascending=False).index
    return table.loc[order].reset_index(drop=True)


def _describe_strength(value: float) -> str:
    if abs(value) < 0.2:
        return "No clear relationship"
    strength = "Weak" if abs(value) < 0.4 else "Moderate" if abs(value) < 0.7 else "Strong"
    return f"{strength}: {'rise together' if value > 0 else 'one rises when the other falls'}"
