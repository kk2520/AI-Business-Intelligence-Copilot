"""Load business data into Pandas DataFrames.

This module is the only place that knows about file formats and databases.
Everything after it works with a plain DataFrame, whatever the source was.
"""

import csv
import os
import re
import zipfile
import zlib
from io import BytesIO, StringIO
from pathlib import Path
from xml.parsers import expat

import pandas as pd
from dotenv import load_dotenv
from openpyxl.utils import column_index_from_string
from pandas.api import types
from sqlalchemy import Engine

from src import database
from src.app_mode import (
    MAX_DEMO_CELLS, MAX_DEMO_COLUMNS, MAX_DEMO_FILE_MB, MAX_DEMO_ROWS, MAX_DEMO_UNPACKED_MB,
    is_public_demo,
)  # fmt: skip

CSV_EXTENSIONS = {".csv"}
EXCEL_EXTENSIONS = {".xlsx", ".xlsm"}
SUPPORTED_EXTENSIONS = CSV_EXTENSIONS | EXCEL_EXTENSIONS

CSV_DELIMITERS = [",", ";", "\t", "|"]


class DataLoadError(Exception):
    """Raised when data cannot be loaded. The message is safe to show to users."""


# --------------------------------------------------------------------------
# Files
# --------------------------------------------------------------------------


def is_excel_file(file_name: str) -> bool:
    """Return True when the file name has a supported Excel extension."""
    return Path(file_name).suffix.lower() in EXCEL_EXTENSIONS


def load_file(
    content: bytes, file_name: str, sheet_name: str | None = None
) -> pd.DataFrame:
    """Load the bytes of a CSV or Excel file into a DataFrame.

    Args:
        content: The raw bytes of the file.
        file_name: Original file name; its extension decides how to read it.
        sheet_name: Excel sheet to read. The first sheet is used when omitted.

    Raises:
        DataLoadError: If the file is unsupported, empty or unreadable.
    """
    extension = Path(file_name).suffix.lower()

    if extension == ".xls":
        raise DataLoadError(
            "Old-style .xls files are not supported. "
            "Open the file in Excel, save it as .xlsx and upload it again."
        )
    if extension not in SUPPORTED_EXTENSIONS:
        supported = ", ".join(sorted(SUPPORTED_EXTENSIONS))
        raise DataLoadError(
            f"'{file_name}' is not a supported file type. Use one of: {supported}."
        )
    if not content:
        raise DataLoadError(f"'{file_name}' is empty.")
    _check_demo_size(content)

    if extension in CSV_EXTENSIONS:
        df = _read_csv(content)
    else:
        df = _read_excel(content, sheet_name)

    if df.empty:
        raise DataLoadError("No data rows were found. Is there data below the header?")

    df.columns = make_unique_names([str(name) for name in df.columns])
    return df


def _check_demo_size(content: bytes) -> None:
    """Refuse files that could use up the memory of the public demo."""
    if not is_public_demo():
        return
    if len(content) > MAX_DEMO_FILE_MB * 1e6:
        raise DataLoadError(f"This demo opens files of up to {MAX_DEMO_FILE_MB} MB.")
    if content.startswith(b"PK"):
        try:
            with zipfile.ZipFile(BytesIO(content)) as archive:
                items = archive.infolist()
                if sum(item.file_size for item in items) > MAX_DEMO_UNPACKED_MB * 1e6:
                    raise DataLoadError("This workbook is too large for the demo when unpacked.")
                for item in items:
                    _check_demo_table(*_measure_sheet(archive.read(item)))
        except (zipfile.BadZipFile, NotImplementedError, RuntimeError, zlib.error):
            return  # Damaged or with a password; opening the workbook reports it.


def _check_demo_table(rows: int, columns: int) -> None:
    if not is_public_demo():
        return
    if rows > MAX_DEMO_ROWS or columns > MAX_DEMO_COLUMNS or rows * columns > MAX_DEMO_CELLS:
        raise DataLoadError(
            f"This table is too large for the demo, which opens up to {MAX_DEMO_ROWS:,} rows, "
            f"{MAX_DEMO_COLUMNS} columns and {MAX_DEMO_CELLS:,} cells. An Excel sheet can also "
            "contain a value far away from the table."
        )


def _measure_sheet(xml: bytes) -> tuple[int, int]:
    """Return the last row and column of a sheet without building the table.

    One value in the last cell of a tiny file would otherwise become a table with 17 billion
    cells. Files that are not sheets give (0, 0).
    """
    rows = columns = row = column = 0

    def start(name: str, attributes: dict[str, str]) -> None:
        nonlocal rows, columns, row, column
        kind = name.rpartition(":")[2]
        if kind == "row":
            number = attributes.get("r", "")
            row, column = int(number) if number.isdecimal() else row + 1, 0
        elif kind == "c":
            place = re.match(r"([A-Za-z]{1,3})(\d*)", attributes.get("r", ""))
            column = column_index_from_string(place[1]) if place else column + 1
            if place and place[2]:
                row = int(place[2])
        rows, columns = max(rows, row), max(columns, column)

    parser = expat.ParserCreate()
    parser.StartElementHandler = start
    try:
        parser.Parse(xml, True)
    except (expat.ExpatError, ValueError):
        pass  # Not XML, or damaged: what was read until here still counts.
    return rows, columns


def list_excel_sheets(content: bytes) -> list[str]:
    """Return the sheet names of an Excel workbook."""
    _check_demo_size(content)
    with _open_workbook(content) as workbook:
        return [str(name) for name in workbook.sheet_names]


def make_unique_names(names: list[str]) -> list[str]:
    """Add _2, _3, ... to repeated names so every column name is unique."""
    unique_names: list[str] = []
    used = set()
    for name in names:
        candidate = name
        number = 2
        while candidate in used:
            candidate = f"{name}_{number}"
            number += 1
        used.add(candidate)
        unique_names.append(candidate)
    return unique_names


def is_protected_code(text: str) -> bool:
    """Return True for digits that would lose information as a number.

    Covers leading zeros (00123), phone numbers (+971501234567) and numbers too
    long to be stored exactly.
    """
    return bool(re.fullmatch(r"0\d+|\+\d{8,}|\d{16,}", text.strip()))


def _read_csv(content: bytes) -> pd.DataFrame:
    text = _decode_text(content)
    # index_col=False stops Pandas from silently using the first column as
    # an index when data rows are longer than the header.
    delimiter = _detect_delimiter(text)
    _check_demo_table(text.count("\n"), _get_header(text).count(delimiter) + 1)
    options = {"sep": delimiter, "index_col": False}
    try:
        df = pd.read_csv(StringIO(text), **options)
        as_text = pd.read_csv(StringIO(text), dtype="str", **options)
    except pd.errors.EmptyDataError as error:
        raise DataLoadError("The CSV file contains no data.") from error
    except pd.errors.ParserError as error:
        raise DataLoadError(
            "The CSV file could not be read because its rows do not all have the "
            f"same structure. Details: {error}"
        ) from error

    # Pandas reads the code 00123 as the number 123. Put such columns back.
    for column in df.columns[[types.is_numeric_dtype(dtype) for dtype in df.dtypes]]:
        if _has_protected_code(as_text[column]):
            df[column] = as_text[column]
    return df


def _has_protected_code(series: pd.Series) -> bool:
    return any(isinstance(v, str) and is_protected_code(v) for v in series.unique())


def _decode_text(content: bytes) -> str:
    """Decode CSV bytes, covering the encodings Excel commonly exports."""
    if content.startswith((b"\xff\xfe", b"\xfe\xff")):
        encodings = ["utf-16"]
    else:
        encodings = ["utf-8-sig", "cp1252"]

    for encoding in encodings:
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise DataLoadError(
        "The text encoding of this file was not recognised. "
        "Save it as 'CSV UTF-8' and upload it again."
    )


def _detect_delimiter(text: str) -> str:
    """Pick the delimiter that splits the header row into the most columns."""
    header = _get_header(text)

    def column_count(delimiter: str) -> int:
        # csv.reader ignores delimiters inside quotes, e.g. "Sales, EUR".
        return len(next(csv.reader([header], delimiter=delimiter), []))

    # max() returns the first best match, so a comma wins any tie.
    try:
        return max(CSV_DELIMITERS, key=column_count)
    except csv.Error as error:
        raise DataLoadError("The first line of this file is too long for a header.") from error


def _get_header(text: str) -> str:
    return next((line for line in text.splitlines() if line.strip()), "")


def _read_excel(content: bytes, sheet_name: str | None) -> pd.DataFrame:
    with _open_workbook(content) as workbook:
        if sheet_name is not None and sheet_name not in workbook.sheet_names:
            raise DataLoadError(f"The workbook has no sheet named '{sheet_name}'.")
        try:
            # Sheet 0 means "the first sheet".
            # dtype=object returns the cells as they are, so that codes stored as
            # text (00123) can be protected before numbers are recognised.
            df = pd.read_excel(workbook, sheet_name=sheet_name or 0, dtype=object)
        except Exception as error:
            raise DataLoadError("This Excel sheet could not be read.") from error

    for column in df.columns:
        df[column] = _infer_excel_type(df[column])
    return df


_TEXT_BOOLEANS = {"True": True, "TRUE": True, "true": True}
_TEXT_BOOLEANS |= {"False": False, "FALSE": False, "false": False}


def _infer_excel_type(cells: pd.Series) -> pd.Series:
    """Give a column of Excel cells its natural type, keeping codes as text."""
    if _has_protected_code(cells):
        # Cells holding real numbers become text too, so the column is consistent.
        return cells.map(str, na_action="ignore").astype("str")

    filled = cells.dropna()
    if len(filled) and all(isinstance(value, str) for value in filled):
        as_bool = filled.map(_TEXT_BOOLEANS)
        if as_bool.notna().all():
            return as_bool.astype(object).reindex(cells.index).infer_objects()

    inferred = cells.infer_objects()
    if types.is_object_dtype(inferred) or types.is_string_dtype(inferred):
        try:
            return pd.to_numeric(inferred)
        except (ValueError, TypeError):
            pass  # Real text, or a mixture that must stay as it is.
    return inferred


def _open_workbook(content: bytes) -> pd.ExcelFile:
    try:
        return pd.ExcelFile(BytesIO(content), engine="openpyxl")
    except Exception as error:
        # openpyxl raises many unrelated exception types for damaged files, so
        # this is one of the few places where a broad "except" is justified.
        raise DataLoadError(
            "The Excel file could not be opened. "
            "It may be damaged or password-protected."
        ) from error


# --------------------------------------------------------------------------
# MySQL (prepared for a later phase; the dashboard does not use this yet)
# --------------------------------------------------------------------------


def create_mysql_engine() -> Engine:
    """Create a read-only engine from the MYSQL_* environment variables.

    SQLAlchemy connects lazily: no connection is opened until the first query.
    """
    load_dotenv()

    required = ["MYSQL_HOST", "MYSQL_USER", "MYSQL_PASSWORD", "MYSQL_DATABASE"]
    missing = [name for name in required if not os.getenv(name)]
    if missing:
        raise DataLoadError(f"Missing database settings in .env: {', '.join(missing)}.")

    try:
        port = int(os.getenv("MYSQL_PORT") or 3306)
    except ValueError as error:
        raise DataLoadError("MYSQL_PORT must be a whole number.") from error

    return database.create_mysql_engine(
        database.ConnectionSettings(
            host=os.environ["MYSQL_HOST"],
            user=os.environ["MYSQL_USER"],
            password=os.environ["MYSQL_PASSWORD"],
            database=os.environ["MYSQL_DATABASE"],
            port=port,
            use_tls=database.read_settings_from_environment()["use_tls"],
        )
    )
