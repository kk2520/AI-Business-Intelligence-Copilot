"""Copy a dataset into a new MySQL table, check it and keep a history.

An import never touches a table that this app did not create, and a failed import
leaves no half-filled table behind.
"""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

import numpy as np
import pandas as pd
from pandas.api import types
from sqlalchemy import (
    BigInteger, Boolean, Column, DateTime, Double, Engine, Index, Integer, MetaData,
    String, Table, Text, func, insert, inspect, select, text, update,
)  # fmt: skip
from sqlalchemy.dialects.mysql import DATETIME, LONGTEXT
from sqlalchemy.exc import SQLAlchemyError

from src.app_mode import DATABASE_BLOCKED, is_public_demo
from src.column_roles import ColumnRoles, is_whole_number_column
from src.database import DatabaseError, explain_error, is_valid_name
from src.transformer import has_id_name

LOG_TABLE = "bi_import_log"
CHUNK_ROWS = 5_000
_LENGTHS = (20, 50, 100, 255, 500)
MAX_INDEX_LENGTH = 500  # Longer text cannot be indexed completely.
_RESERVED = set(
    "add all and as asc between by case column create cross current_date date day default "
    "delete desc describe distinct drop else exists false float for from group having if in "
    "index insert int integer interval into is join key keys left like limit lines long "
    "match month not null on or order outer primary range rank read references right row "
    "rows select set show system table then to true union unique update usage use using "
    "values when where window with write year".split()
)

_log_metadata = MetaData()
import_log = Table(
    LOG_TABLE, _log_metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("table_name", String(64), nullable=False),
    Column("source_name", String(255), nullable=False),
    Column("status", String(20), nullable=False),  # running, done, failed or replaced
    Column("rows_expected", BigInteger, nullable=False),
    Column("rows_imported", BigInteger),
    Column("started_at", DateTime, nullable=False),
    Column("finished_at", DateTime),
    Column("message", String(500), nullable=False),
    # Where every column came from, and the changes made in the app before the import.
    Column("lineage", Text, nullable=False),
)  # fmt: skip


@dataclass(frozen=True)
class ColumnPlan:
    """How one column will be stored."""

    source: str
    name: str
    type_name: str  # For people, such as "Text (50)"
    sql_type: object
    has_missing: bool
    note: str = ""


@dataclass(frozen=True)
class IndexSuggestion:
    column: str
    reason: str


@dataclass(frozen=True)
class ImportResult:
    table: str
    rows: int
    seconds: float


# --------------------------------------------------------------------------
# Planning
# --------------------------------------------------------------------------


def suggest_table_name(name: str) -> str:
    """Return a safe table name for a file, such as 'sales_2025' for 'Sales 2025.xlsx'."""
    base = re.sub(r"\.(csv|xlsx|xlsm)\b", "", name, flags=re.IGNORECASE)
    return _clean_name(base, "dataset")[:50].rstrip("_")


def _clean_name(name: str, fallback: str) -> str:
    # "InvoiceDate" becomes "invoice_date", which stays recognisable as a date.
    words = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", str(name)).lower()
    cleaned = re.sub(r"[^a-z0-9]+", "_", words).strip("_") or fallback
    if cleaned[0].isdigit() or cleaned in _RESERVED:
        cleaned = f"c_{cleaned}"
    return cleaned


def plan_import(df: pd.DataFrame) -> list[ColumnPlan]:
    """Choose a name and a type for every column."""
    plans: list[ColumnPlan] = []
    used: set[str] = set()
    for position, source in enumerate(df.columns):
        base = _clean_name(source, f"column_{position + 1}")[:55]
        name, number = base, 2
        while name in used:
            name, number = f"{base}_{number}", number + 1
        used.add(name)
        series = df.iloc[:, position]
        type_name, sql_type, note = _choose_type(series)
        plans.append(
            ColumnPlan(str(source), name, type_name, sql_type, bool(series.isna().any()), note)
        )
    return plans


def _choose_type(series: pd.Series) -> tuple[str, object, str]:
    if types.is_bool_dtype(series):
        return "True/False", Boolean(), ""
    if types.is_integer_dtype(series):
        known = series.dropna()
        if len(known) and (known.max() >= 2**31 or known.min() < -(2**31)):
            return "Whole number (large)", BigInteger(), ""
        return "Whole number", Integer(), ""
    if types.is_numeric_dtype(series):
        if has_id_name(str(series.name)) and is_whole_number_column(series):
            # Pandas stores a whole number column with gaps as decimals.
            return "Whole number", BigInteger(), ""
        infinite = int(np.isinf(series.astype("float64")).sum())
        note = f"{infinite:,} infinite values are stored as missing" if infinite else ""
        return "Decimal number", Double(), note
    if types.is_datetime64_any_dtype(series):
        has_zone = isinstance(series.dtype, pd.DatetimeTZDtype)
        note = "Stored in UTC" if has_zone else ""
        return "Date and time", DateTime().with_variant(DATETIME(fsp=6), "mysql"), note
    # Every different value is measured once; long columns repeat most of them.
    longest = max((len(to_text(value)) for value in _get_different_values(series)), default=0)
    note = "" if isinstance(series.dtype, pd.StringDtype) else "Mixed values are stored as text"
    for length in _LENGTHS:
        # Some room is left for longer values later.
        if longest * 1.2 <= length:
            return f"Text ({length})", String(length), note
    return "Long text", Text().with_variant(LONGTEXT(), "mysql"), note


def _get_different_values(series: pd.Series) -> list:
    if isinstance(series.dtype, pd.StringDtype):
        return series.dropna().unique().tolist()
    # Python treats 1 and True as equal, so mixed columns are read completely.
    return series.dropna().tolist()


def to_text(value: object) -> str:
    # Excel stores a code such as 85123 as the number 85123.0.
    return str(int(value)) if isinstance(value, float) and value.is_integer() else str(value)


def check_before_import(df: pd.DataFrame, plans: list[ColumnPlan]) -> list[str]:
    """Return problems worth knowing before an import. None of them is changed."""
    issues = []
    if not len(df):
        issues.append("The dataset has no rows.")
    duplicates = int(df.duplicated().sum())
    if duplicates:
        issues.append(f"{duplicates:,} rows exactly repeat an earlier row. All are imported.")
    for position, plan in enumerate(plans):
        missing = int(df.iloc[:, position].isna().sum())
        if len(df) and missing == len(df):
            issues.append(f"{plan.source} is empty.")
        elif len(df) and missing / len(df) > 0.5:
            issues.append(f"{plan.source} is missing in {missing / len(df):.0%} of the rows.")
        if plan.note:
            issues.append(f"{plan.source}: {plan.note}.")
    return issues


def recommend_indexes(
    df: pd.DataFrame, plans: list[ColumnPlan], roles: ColumnRoles
) -> list[IndexSuggestion]:
    """Suggest indexes for columns that filters, joins and groups usually use."""
    reasons = {
        roles.date: "Periods and trends filter on it",
        roles.order: "Lines of one order are counted together",
        roles.customer: "Customer questions group by it",
        roles.product: "Product questions group by it",
        roles.country: "Reports filter on it",
        roles.category: "Reports filter on it",
    }
    suggestions = []
    for position, plan in enumerate(plans):
        reason = reasons.get(plan.source)
        if reason is None or "Long text" in plan.type_name:
            continue
        distinct = df.iloc[:, position].nunique()
        # An index on a handful of values rarely helps the server.
        if distinct >= 10:
            suggestions.append(IndexSuggestion(plan.name, f"{reason} ({distinct:,} values)"))
    return suggestions


# --------------------------------------------------------------------------
# Importing
# --------------------------------------------------------------------------


def import_dataset(
    engine: Engine, df: pd.DataFrame, table_name: str, plans: list[ColumnPlan],
    source_name: str, changes: list[str] = (), indexes: list[str] = (),
    replace: bool = False, on_progress: Callable[[int], None] | None = None,
) -> ImportResult:
    """Create a table from the dataset and check the number of rows.

    Args:
        changes: Conversions and cleaning steps already applied, for the lineage.
        indexes: Names of the new columns to index.
        replace: Replace a table that this app created earlier.

    Raises:
        DatabaseError: If the name is taken or the import fails. A table that existed
            before is then unchanged.
    """
    if is_public_demo():
        raise DatabaseError(DATABASE_BLOCKED)
    if not is_valid_name(table_name) or table_name == LOG_TABLE:
        raise DatabaseError(
            "Use a table name of up to 50 letters, digits and underscores that does not "
            "start with a digit."
        )
    if not plans or not len(df):
        raise DatabaseError("There is nothing to import.")
    started = datetime.now(UTC).replace(tzinfo=None)
    try:
        _log_metadata.create_all(engine)
        exists = inspect(engine).has_table(table_name)
        if exists and not replace:
            raise DatabaseError(f"The table '{table_name}' already exists.")
        if exists and not was_created_here(engine, table_name):
            raise DatabaseError(
                f"'{table_name}' was not created by this app, so it cannot be replaced."
            )
        log_id = _start_log(engine, table_name, source_name, df, plans, changes, started)
    except SQLAlchemyError as error:
        raise DatabaseError(explain_error(error)) from error

    # A replacement is filled next to the old table, which stays in use until the end.
    target = f"{table_name}__new" if exists else table_name
    metadata = MetaData()
    table = Table(
        target, metadata,
        *[Column(p.name, p.sql_type, nullable=True) for p in plans],
        mysql_charset="utf8mb4",
    )  # fmt: skip
    try:
        if exists:
            metadata.drop_all(engine)  # Left over from an import that was interrupted.
        metadata.create_all(engine)
        _insert_rows(engine, table, df, on_progress)
        for name in indexes:
            Index(f"ix_{name}", table.c[name]).create(engine)
        with engine.connect() as connection:
            stored = connection.execute(select(func.count()).select_from(table)).scalar()
        if stored != len(df):
            raise DatabaseError(f"Only {stored:,} of {len(df):,} rows arrived.")
        if exists:
            _swap_tables(engine, table_name, target)
    except (SQLAlchemyError, DatabaseError) as error:
        message = str(error) if isinstance(error, DatabaseError) else explain_error(error)
        _clean_up(engine, metadata, log_id, message)
        raise DatabaseError(f"The import failed and was undone. {message}") from error
    finished = datetime.now(UTC).replace(tzinfo=None)
    with engine.begin() as connection:
        connection.execute(
            update(import_log)
            .where(import_log.c.table_name == table_name, import_log.c.status == "done")
            .values(status="replaced")
        )
        connection.execute(
            update(import_log).where(import_log.c.id == log_id)
            .values(status="done", rows_imported=stored, finished_at=finished)
        )  # fmt: skip
    return ImportResult(table_name, stored, (finished - started).total_seconds())


def was_created_here(engine: Engine, table_name: str) -> bool:
    if not inspect(engine).has_table(LOG_TABLE):
        return False
    query = select(import_log.c.id).where(
        import_log.c.table_name == table_name, import_log.c.status == "done"
    )
    with engine.connect() as connection:
        return connection.execute(query).first() is not None


def _start_log(engine, table_name, source_name, df, plans, changes, started) -> int:
    lineage = {
        "columns": [{"from": p.source, "to": p.name, "type": p.type_name} for p in plans],
        "changes": list(changes),
    }
    with engine.begin() as connection:
        result = connection.execute(
            insert(import_log).values(
                table_name=table_name, source_name=source_name[:255], status="running",
                rows_expected=len(df), started_at=started, message="",
                lineage=json.dumps(lineage, ensure_ascii=False)[:60_000],
            )
        )  # fmt: skip
        return result.inserted_primary_key[0]


def _insert_rows(engine, table, df, on_progress) -> None:
    names = [c.name for c in table.columns]
    with engine.begin() as connection:
        for first in range(0, len(df), CHUNK_ROWS):
            part = df.iloc[first : first + CHUNK_ROWS]
            columns = [to_sql_values(part.iloc[:, i]) for i in range(len(names))]
            connection.execute(insert(table), [dict(zip(names, row)) for row in zip(*columns)])
            if on_progress:
                on_progress(first + len(part))


def to_sql_values(series: pd.Series) -> list:
    """Return plain Python values, with None for everything that is missing."""
    if isinstance(series.dtype, pd.DatetimeTZDtype):
        series = series.dt.tz_convert("UTC").dt.tz_localize(None)
    if types.is_datetime64_any_dtype(series):
        return [None if pd.isna(v) else v.to_pydatetime(warn=False) for v in series]
    if types.is_float_dtype(series):
        series = series.astype("float64")
        return [v if np.isfinite(v) else None for v in series.tolist()]
    if types.is_numeric_dtype(series):  # Whole numbers and booleans
        return [None if v is pd.NA else v for v in series.tolist()]
    if isinstance(series.dtype, pd.StringDtype):  # Text needs no conversion.
        return [v if isinstance(v, str) else None for v in series.tolist()]
    return [None if pd.isna(v) else to_text(v) for v in series.tolist()]


def _swap_tables(engine: Engine, name: str, new: str) -> None:
    """Put the new table in the place of the old one. The names were checked before."""
    old = f"{name}__old"
    with engine.begin() as connection:
        if engine.dialect.name == "mysql":
            # One statement, so there is never a moment without a table.
            connection.execute(text(f"RENAME TABLE `{name}` TO `{old}`, `{new}` TO `{name}`"))
            connection.execute(text(f"DROP TABLE `{old}`"))
        else:
            connection.execute(text(f'DROP TABLE "{name}"'))
            connection.execute(text(f'ALTER TABLE "{new}" RENAME TO "{name}"'))


def _clean_up(engine: Engine, metadata: MetaData, log_id: int, message: str) -> None:
    """Remove the half-filled table, which this import created itself."""
    try:
        metadata.drop_all(engine)
        with engine.begin() as connection:
            connection.execute(
                update(import_log).where(import_log.c.id == log_id)
                .values(status="failed", message=message[:500],
                        finished_at=datetime.now(UTC).replace(tzinfo=None))
            )  # fmt: skip
    except SQLAlchemyError:
        # The connection itself is gone. The original error is the one to report.
        pass


def get_import_history(engine: Engine) -> pd.DataFrame:
    """Return the imports, newest first."""
    try:
        if not inspect(engine).has_table(LOG_TABLE):
            return pd.DataFrame(columns=[c.name for c in import_log.columns])
        with engine.connect() as connection:
            query = select(import_log).order_by(import_log.c.id.desc()).limit(200)
            return pd.DataFrame(connection.execute(query).mappings().all(),
                                columns=[c.name for c in import_log.columns])  # fmt: skip
    except SQLAlchemyError as error:
        raise DatabaseError(explain_error(error)) from error
