"""Connect to MySQL and read tables.

Every connection from here is read-only at the level of the session, which is a second
layer: the main protection is a database account that only has the SELECT permission.
Writing happens only in db_import.py.
"""

import os
import re
import ssl
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd
from dotenv import load_dotenv
from sqlalchemy import (
    URL, Engine, MetaData, Table, create_engine, event, func, inspect, select, text,
)  # fmt: skip
from sqlalchemy import types as sql_types
from sqlalchemy.exc import DBAPIError, NoSuchTableError, SQLAlchemyError

from src.app_mode import DATABASE_BLOCKED, is_public_demo

CONNECT_TIMEOUT = 5  # Seconds
READ_TIMEOUT = 120
CHUNK_ROWS = 20_000
MAX_SAFE_FLOAT = 2**53  # Larger whole numbers lose digits when stored as a float.
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}

# What a user can do about the most common MySQL errors.
_ERRORS = {
    1044: "This account has no permission for that database.",
    1045: "The user name or password was not accepted.",
    1049: "That database does not exist on the server.",
    1050: "A table with that name already exists.",
    1142: "This account has no permission for that action.",
    1143: "This account has no permission to read one of the columns.",
    1146: "That table does not exist.",
    1227: "This account has no permission for that action.",
    1792: "Changes are not allowed: this connection is read-only.",
    2003: "The server could not be reached. Check that MySQL is running, the host and the port.",
    2006: "The connection was lost. Try again.",
    2013: "The connection was lost, or the query took too long.",
    3024: "The query took too long and was stopped.",
}
# For these errors the server's own text says what is wrong with the SQL.
_ERRORS_WITH_DETAIL = {1052, 1054, 1055, 1056, 1064, 1111, 1140, 1305, 1582, 1630}


class DatabaseError(Exception):
    """A database problem. The message is safe to show to users."""


@dataclass(frozen=True)
class ConnectionSettings:
    """How to reach a MySQL server. The password never appears in text output."""

    host: str
    user: str
    password: str = field(repr=False)
    database: str
    port: int = 3306
    use_tls: bool = False

    @property
    def is_local(self) -> bool:
        return self.host.lower() in LOCAL_HOSTS

    def describe(self) -> str:
        return f"{self.database} on {self.host}:{self.port}"


@dataclass(frozen=True)
class TableInfo:
    name: str
    kind: str  # "table" or "view"
    columns: pd.DataFrame
    indexes: pd.DataFrame
    foreign_keys: pd.DataFrame


@dataclass(frozen=True)
class LoadedTable:
    data: pd.DataFrame
    is_complete: bool  # False when the row limit cut the table off.
    notes: list[str]


def read_settings_from_environment() -> dict[str, Any]:
    """Return the MYSQL_* settings; missing ones are empty."""
    if is_public_demo():
        return {"host": "", "port": 3306, "user": "", "password": "", "database": "", "use_tls": False}
    load_dotenv()
    port = os.getenv("MYSQL_PORT") or "3306"
    return {
        "host": os.getenv("MYSQL_HOST", ""),
        "port": int(port) if port.isdigit() else 3306,
        "user": os.getenv("MYSQL_USER", ""),
        "password": os.getenv("MYSQL_PASSWORD", ""),
        "database": os.getenv("MYSQL_DATABASE", ""),
        "use_tls": os.getenv("MYSQL_TLS", "").strip().lower() in {"1", "true", "yes"},
    }


def create_mysql_engine(settings: ConnectionSettings, read_only: bool = True) -> Engine:
    """Create a small connection pool. Nothing connects before the first query.

    Every MySQL connection of the app starts here, so the public demo is blocked here.
    """
    if is_public_demo():
        raise DatabaseError(DATABASE_BLOCKED)
    if not (settings.host and settings.user and settings.database):
        raise DatabaseError("Enter a host, a user and a database.")
    options: dict[str, Any] = {
        "connect_timeout": CONNECT_TIMEOUT, "read_timeout": READ_TIMEOUT,
        "charset": "utf8mb4", "local_infile": False,
    }  # fmt: skip
    if settings.use_tls:
        # Also checks the certificate and the host name of the server.
        options["ssl"] = ssl.create_default_context()
    url = URL.create(
        "mysql+pymysql", settings.user, settings.password, settings.host, settings.port,
        settings.database,
    )  # fmt: skip
    engine = create_engine(
        url, connect_args=options, pool_size=3, max_overflow=2, pool_timeout=10,
        pool_pre_ping=True, pool_recycle=1800, hide_parameters=True,
    )  # fmt: skip
    if read_only:

        @event.listens_for(engine, "connect")
        def make_read_only(connection, _):
            with connection.cursor() as cursor:
                cursor.execute("SET SESSION TRANSACTION READ ONLY")

    return engine


def explain_error(error: Exception) -> str:
    """Turn a driver error into a message without connection details."""
    original = getattr(error, "orig", None) or error
    arguments = getattr(original, "args", ())
    code = arguments[0] if arguments and isinstance(arguments[0], int) else None
    if isinstance(original, ssl.SSLError) or "certificate" in str(original).lower():
        return "The secure connection failed: the server's certificate was not accepted."
    if code in _ERRORS:
        return _ERRORS[code]
    if code in _ERRORS_WITH_DETAIL and len(arguments) > 1:
        return f"The database could not run this: {arguments[1]}"
    if isinstance(error, NoSuchTableError):
        return "That table does not exist."
    return f"The database reported an error{f' ({code})' if code else ''}."


def check_connection(engine: Engine) -> str:
    """Connect once and return the server version.

    Raises:
        DatabaseError: If the connection fails.
    """
    try:
        with engine.connect() as connection:
            return str(connection.execute(text("SELECT VERSION()")).scalar())
    except (SQLAlchemyError, RuntimeError, OSError) as error:
        raise DatabaseError(explain_error(error)) from error


def list_tables(engine: Engine) -> pd.DataFrame:
    """Return the name and kind of every table and view."""
    try:
        inspector = inspect(engine)
        rows = [(name, "table") for name in inspector.get_table_names()]
        rows += [(name, "view") for name in inspector.get_view_names()]
    except SQLAlchemyError as error:
        raise DatabaseError(explain_error(error)) from error
    return pd.DataFrame(sorted(rows), columns=["name", "kind"])


def describe_table(engine: Engine, name: str) -> TableInfo:
    """Return the columns, indexes and foreign keys of one table or view."""
    kind = _find_kind(engine, name)
    try:
        inspector = inspect(engine)
        primary = inspector.get_pk_constraint(name).get("constrained_columns") or []
        columns = [
            {"column": c["name"], "type": str(c["type"]), "optional": bool(c["nullable"]),
             "primary_key": c["name"] in primary, "comment": c.get("comment") or ""}
            for c in inspector.get_columns(name)
        ]  # fmt: skip
        indexes = [
            {"index": i["name"], "columns": ", ".join(c or "(expression)" for c in i["column_names"]),
             "unique": bool(i["unique"])}
            for i in inspector.get_indexes(name)
        ]  # fmt: skip
        keys = [
            {"columns": ", ".join(k["constrained_columns"]), "refers_to_table": k["referred_table"],
             "refers_to_columns": ", ".join(k["referred_columns"])}
            for k in inspector.get_foreign_keys(name)
        ]  # fmt: skip
    except SQLAlchemyError as error:
        raise DatabaseError(explain_error(error)) from error
    return TableInfo(
        name, kind, pd.DataFrame(columns),
        pd.DataFrame(indexes, columns=["index", "columns", "unique"]),
        pd.DataFrame(keys, columns=["columns", "refers_to_table", "refers_to_columns"]),
    )  # fmt: skip


def _find_kind(engine: Engine, name: str) -> str:
    """Only names that the server listed itself are ever used in a query."""
    tables = list_tables(engine).set_index("name")["kind"]
    if name not in tables:
        raise DatabaseError("That table does not exist.")
    return tables[name]


def count_rows(engine: Engine, name: str) -> int:
    """Count the rows exactly. This can take a while for a very large table."""
    _find_kind(engine, name)
    try:
        table = Table(name, MetaData(), autoload_with=engine, resolve_fks=False)
        with engine.connect() as connection:
            return connection.execute(select(func.count()).select_from(table)).scalar()
    except SQLAlchemyError as error:
        raise DatabaseError(explain_error(error)) from error


def load_table(
    engine: Engine, name: str, limit: int, columns: list[str] | None = None,
    on_progress: Callable[[int], None] | None = None,
) -> LoadedTable:
    """Read up to `limit` rows in parts, so the progress is visible.

    Args:
        on_progress: Called with the number of rows read so far.
    """
    _find_kind(engine, name)
    try:
        table = Table(name, MetaData(), autoload_with=engine, resolve_fks=False)
        unknown = set(columns or []) - set(table.columns.keys())
        if unknown:
            raise DatabaseError(f"Unknown columns: {', '.join(sorted(unknown))}.")
        chosen = [c for c in table.columns if not columns or c.name in columns]
        binary = [c.name for c in chosen if isinstance(c.type, sql_types.LargeBinary | sql_types.BINARY)]
        chosen = [c for c in chosen if c.name not in binary]
        if not chosen:
            raise DatabaseError("This table has no columns that can be analysed.")
        rows: list[tuple] = []
        with engine.connect().execution_options(stream_results=True) as connection:
            # One extra row shows whether the limit cut something off.
            result = connection.execute(select(*chosen).limit(limit + 1))
            for part in result.partitions(CHUNK_ROWS):
                rows += map(tuple, part)
                if on_progress:
                    on_progress(min(len(rows), limit))
    except SQLAlchemyError as error:
        raise DatabaseError(explain_error(error)) from error
    data = pd.DataFrame(rows[:limit], columns=[c.name for c in chosen])
    data, notes = tidy_types(data)
    if binary:
        notes.append(f"Left out, because they hold binary data: {', '.join(binary)}.")
    return LoadedTable(data, len(rows) <= limit, notes)


def tidy_types(data: pd.DataFrame) -> tuple[pd.DataFrame, list[str]]:
    """Turn database values such as Decimal and date into types that Pandas analyses."""
    result, notes = {}, []
    for position, column in enumerate(data.columns):
        values = data.iloc[:, position]
        if not pd.api.types.is_object_dtype(values):
            if pd.api.types.is_float_dtype(values):
                values = values.astype("float64")
            result[column] = values
            continue
        kind = pd.api.types.infer_dtype(values, skipna=True)
        if kind == "decimal":
            values = values.astype("float64")
        elif kind in ("integer", "mixed-integer-float", "floating"):
            known = values.dropna()
            if kind == "integer" and len(known) and max(abs(v) for v in known) > MAX_SAFE_FLOAT:
                values = values.map(str, na_action="ignore").astype("str")
                notes.append(f"{column} is loaded as text, because its numbers are very long.")
            else:
                values = pd.to_numeric(values)
        elif kind in ("date", "datetime", "datetime64"):
            values = pd.to_datetime(values, errors="coerce")
        elif kind != "boolean":
            # Text, but also times and JSON. MySQL's zero date arrives as text as well.
            values = values.map(str, na_action="ignore").astype("str")
        lost = int(values.isna().sum() - data.iloc[:, position].isna().sum())
        if lost:
            notes.append(f"{column}: {lost:,} values could not be read and are missing.")
        result[column] = values
    tidy = pd.DataFrame(result) if result else data
    return tidy.replace({np.inf: np.nan, -np.inf: np.nan}), notes


def is_valid_name(name: str) -> bool:
    """Return True for table names that need no quoting in any query."""
    return bool(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,49}", name))
