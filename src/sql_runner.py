"""Run checked SQL, on the current dataset or on MySQL, with limits on rows and time."""

import sqlite3
import threading
import time
from dataclasses import dataclass, field
from typing import Protocol

import pandas as pd
from sqlalchemy import Engine, inspect
from sqlalchemy.exc import SQLAlchemyError

from src import db_import
from src.app_mode import DATABASE_BLOCKED, is_public_demo
from src.database import DatabaseError, explain_error, list_tables, tidy_types
from src.sql_guard import SafeQuery

DATASET_TABLE = "dataset"
MAX_TABLES = 40  # A larger schema would make every question to Claude expensive.
MAX_VALUE_BYTES = 1_000_000
MAX_RESULT_CHARACTERS = 50_000_000  # Many long texts could otherwise fill the memory.


@dataclass(frozen=True)
class Schema:
    """What a query may use."""

    tables: dict[str, dict[str, str]]  # Table -> column -> type
    links: list[str] = field(default_factory=list)  # Such as "sale.shop_id -> shop.id"
    is_complete: bool = True


@dataclass(frozen=True)
class QueryResult:
    data: pd.DataFrame
    is_complete: bool  # False when the row limit cut the result off.
    seconds: float
    notes: list[str]


class Backend(Protocol):
    """A place where checked SQL can run."""

    dialect: str
    schema: Schema

    def run(self, query: SafeQuery, limit: int, timeout: float) -> QueryResult: ...


class DatasetBackend:
    """The current dataset as one table in a private SQLite database in memory."""

    dialect = "sqlite"

    def __init__(self, df: pd.DataFrame) -> None:
        self.plans = db_import.plan_import(df)
        self._lock = threading.Lock()
        # Streamlit runs every click in another thread; the lock keeps them apart.
        self._connection = sqlite3.connect(":memory:", check_same_thread=False)
        columns = {}
        for position, plan in enumerate(self.plans):
            columns[plan.name] = _get_sqlite_type(df.iloc[:, position])
        created = ", ".join(f'"{name}" {kind}' for name, kind in columns.items())
        self._connection.execute(f'CREATE TABLE "{DATASET_TABLE}" ({created})')
        values = [_to_sqlite_values(df.iloc[:, i]) for i in range(len(columns))]
        marks = ", ".join("?" * len(columns))
        self._connection.executemany(
            f'INSERT INTO "{DATASET_TABLE}" VALUES ({marks})', zip(*values)
        )
        self._connection.commit()
        self._connection.execute("PRAGMA query_only = ON")
        self._connection.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MAX_VALUE_BYTES)
        # From here on SQLite itself refuses everything except reading this table.
        self._connection.set_authorizer(_allow_reading)
        self.schema = Schema({DATASET_TABLE: columns})

    def run(self, query: SafeQuery, limit: int, timeout: float) -> QueryResult:
        started = time.monotonic()
        with self._lock:
            self._connection.set_progress_handler(
                lambda: time.monotonic() - started > timeout, 10_000
            )
            try:
                cursor = self._connection.execute(query.sql)
                rows = _fetch(cursor, limit + 1)
                names = [column[0] for column in cursor.description]
                cursor.close()
            except sqlite3.Error as error:
                if "interrupted" in str(error):
                    raise DatabaseError("The query took too long and was stopped.") from error
                raise DatabaseError(f"The SQL could not run: {error}.") from error
            finally:
                self._connection.set_progress_handler(None, 0)
        return _make_result(rows, names, limit, started)


class MySqlBackend:
    """A connected MySQL database. The engine must be a read-only one."""

    dialect = "mysql"

    def __init__(self, engine: Engine) -> None:
        if is_public_demo():
            raise DatabaseError(DATABASE_BLOCKED)
        self._engine = engine
        names = [n for n in list_tables(engine)["name"] if n != db_import.LOG_TABLE]
        tables, links = {}, []
        try:
            inspector = inspect(engine)
            for name in names[:MAX_TABLES]:
                tables[name] = {c["name"]: str(c["type"]) for c in inspector.get_columns(name)}
                for key in inspector.get_foreign_keys(name):
                    pairs = zip(key["constrained_columns"], key["referred_columns"])
                    links += [f"{name}.{a} -> {key['referred_table']}.{b}" for a, b in pairs]
        except SQLAlchemyError as error:
            raise DatabaseError(explain_error(error)) from error
        self.schema = Schema(tables, links, len(names) <= MAX_TABLES)

    def run(self, query: SafeQuery, limit: int, timeout: float) -> QueryResult:
        started = time.monotonic()
        # Without parameters, a "%" in the SQL is not read as a placeholder.
        options = {"no_parameters": True, "stream_results": True}
        try:
            with self._engine.connect() as connection:
                connection.exec_driver_sql(
                    f"SET SESSION max_execution_time = {int(timeout * 1000)}, "
                    f"sql_select_limit = {int(limit) + 1}"
                )
                try:
                    result = connection.execution_options(**options).exec_driver_sql(query.sql)
                    names = list(result.keys())
                    rows = [tuple(row) for row in result.fetchmany(limit + 1)]
                    result.close()
                finally:
                    # The limits must not apply to whatever uses the connection next.
                    connection.invalidate()
        except SQLAlchemyError as error:
            raise DatabaseError(explain_error(error)) from error
        return _make_result(rows, names, limit, started)


def _fetch(cursor: sqlite3.Cursor, limit: int) -> list[tuple]:
    rows, size = [], 0
    while len(rows) < limit and (row := cursor.fetchone()) is not None:
        size += sum(len(value) for value in row if isinstance(value, str | bytes))
        if size > MAX_RESULT_CHARACTERS:
            raise DatabaseError("The result is too large. Choose fewer rows or columns.")
        rows.append(row)
    return rows


def _allow_reading(action, first, second, database, source) -> int:
    allowed = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_FUNCTION}
    if action in allowed or (action == sqlite3.SQLITE_READ and first == DATASET_TABLE):
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def _get_sqlite_type(series: pd.Series) -> str:
    if pd.api.types.is_bool_dtype(series) or pd.api.types.is_integer_dtype(series):
        return "INTEGER"
    if pd.api.types.is_numeric_dtype(series):
        return "REAL"
    return "DATETIME" if pd.api.types.is_datetime64_any_dtype(series) else "TEXT"


def _to_sqlite_values(series: pd.Series) -> list:
    values = db_import.to_sql_values(series)
    if pd.api.types.is_datetime64_any_dtype(series):
        # SQLite has no date type; its date functions read this text format.
        texts = {v: v.isoformat(" ", "seconds") for v in set(values) if v is not None}
        return [texts.get(v) for v in values]
    return values


def _make_result(rows: list[tuple], names: list[str], limit: int, started: float) -> QueryResult:
    unique: list[str] = []
    for name in names:
        candidate, number = name, 2
        while candidate in unique:
            candidate, number = f"{name}_{number}", number + 1
        unique.append(candidate)
    data, notes = tidy_types(pd.DataFrame(rows[:limit], columns=unique))
    return QueryResult(data, len(rows) <= limit, time.monotonic() - started, notes)
