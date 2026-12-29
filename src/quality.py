"""Find data problems and collect them in a report. Nothing is changed here."""

from datetime import date

import pandas as pd

from src import analytics
from src.report import Report, Section, Table


def find_issues(df: pd.DataFrame) -> pd.DataFrame:
    """Return one row for each problem: column, problem, rows affected and advice."""
    issues = []

    def add(column: str, problem: str, rows: int, advice: str) -> None:
        if rows:
            issues.append((column, problem, int(rows), advice))

    add("(all)", "Repeated rows", df.duplicated().sum(),
        "Check if they are mistakes. Two identical sales can both be real.")  # fmt: skip
    add("(all)", "Completely empty rows", df.isna().all(axis=1).sum(), "Remove them in Clean data.")
    for position, name in enumerate(df.columns):
        values = df.iloc[:, position]  # By position, because names can occur twice.
        known = values.dropna()
        add(name, "Missing values", len(values) - len(known),
            "Find out why. Filling them changes totals and averages.")  # fmt: skip
        if len(known) > 1 and known.nunique() == 1:
            add(name, "The same value in every filled row", len(known), "It cannot explain differences.")
        if pd.api.types.is_datetime64_any_dtype(known):
            future = pd.to_datetime(known) > pd.Timestamp.now(tz=known.dt.tz)
            add(name, "Dates in the future", future.sum(), "Check if they are planned or typing errors.")
        elif pd.api.types.is_numeric_dtype(known) and not pd.api.types.is_bool_dtype(known):
            add(name, "Negative numbers", (known < 0).sum(), "Returns are normal; other cases may be errors.")
        elif not pd.api.types.is_bool_dtype(known):
            is_text = known.map(lambda v: isinstance(v, str))
            if is_text.any() and not is_text.all():
                add(name, "Text and numbers mixed", min(is_text.sum(), (~is_text).sum()),
                    "Codes can stay mixed. Convert amounts in Convert types.")  # fmt: skip
            texts = known[is_text].astype("str")
            add(name, "Spaces around text", (texts != texts.str.strip()).sum(), "Trim them in Clean data.")
    return pd.DataFrame(issues, columns=["Column", "Problem", "Rows", "Advice"])


def build_quality_report(
    df: pd.DataFrame, name: str, changes: tuple[str, ...], issues: pd.DataFrame | None = None
) -> Report:
    """Collect the checks and the history of changes, ready for make_excel()."""
    issues = find_issues(df) if issues is None else issues
    overview = analytics.get_overview(df)
    history = pd.DataFrame(
        {"Step": range(1, len(changes) + 1), "Change": list(changes)}
    )  # fmt: skip
    sections = [
        Section("issues", "Problems", tables=[
            Table("Problems", issues, {"Rows": "number"}, "Rows affected in each column")]),
        Section("columns", "Columns", tables=[
            Table("Columns", analytics.get_column_profile(df), {}, "All rows of the current data")]),
        Section("history", "History", tables=[
            Table("Changes since the upload", history, {}, "Conversions first, then cleaning")]),
    ]  # fmt: skip
    summary = [
        f"{overview.rows:,} rows and {overview.columns:,} columns.",
        f"{overview.missing_cells:,} missing cells ({overview.missing_percent:.1f}%).",
        f"{overview.duplicate_rows:,} rows repeat an earlier row.",
    ]
    facts = [("Data", name), ("Changes", str(len(changes)))]
    return Report("Data quality report", date.today(), facts, summary, sections, [])
