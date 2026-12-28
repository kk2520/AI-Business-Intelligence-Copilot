"""Load business data into Pandas DataFrames.

This module is the only place that knows about file formats and databases.
Everything after it works with a plain DataFrame, whatever the source was.
"""

import csv
import os
from io import BytesIO, StringIO
from pathlib import Path

import pandas as pd
from dotenv import load_dotenv
from sqlalchemy import URL, Engine, create_engine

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

    if extension in CSV_EXTENSIONS:
        df = _read_csv(content)
    else:
        df = _read_excel(content, sheet_name)

    if df.empty:
        raise DataLoadError("No data rows were found. Is there data below the header?")

    df.columns = make_unique_names([str(name) for name in df.columns])
    return df


def list_excel_sheets(content: bytes) -> list[str]:
    """Return the sheet names of an Excel workbook."""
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


def _read_csv(content: bytes) -> pd.DataFrame:
    text = _decode_text(content)
    try:
        # index_col=False stops Pandas from silently using the first column as
        # an index when data rows are longer than the header.
        return pd.read_csv(
            StringIO(text), sep=_detect_delimiter(text), index_col=False
        )
    except pd.errors.EmptyDataError as error:
        raise DataLoadError("The CSV file contains no data.") from error
    except pd.errors.ParserError as error:
        raise DataLoadError(
            "The CSV file could not be read because its rows do not all have the "
            f"same structure. Details: {error}"
        ) from error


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
    header = next((line for line in text.splitlines() if line.strip()), "")

    def column_count(delimiter: str) -> int:
        # csv.reader ignores delimiters inside quotes, e.g. "Sales, EUR".
        return len(next(csv.reader([header], delimiter=delimiter), []))

    # max() returns the first best match, so a comma wins any tie.
    return max(CSV_DELIMITERS, key=column_count)


def _read_excel(content: bytes, sheet_name: str | None) -> pd.DataFrame:
    with _open_workbook(content) as workbook:
        if sheet_name is not None and sheet_name not in workbook.sheet_names:
            raise DataLoadError(f"The workbook has no sheet named '{sheet_name}'.")
        try:
            # Sheet 0 means "the first sheet".
            return pd.read_excel(workbook, sheet_name=sheet_name or 0)
        except Exception as error:
            raise DataLoadError("This Excel sheet could not be read.") from error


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
    """Create a SQLAlchemy engine from the MYSQL_* environment variables.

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

    # URL.create escapes special characters in the password for us.
    url = URL.create(
        drivername="mysql+pymysql",
        username=os.environ["MYSQL_USER"],
        password=os.environ["MYSQL_PASSWORD"],
        host=os.environ["MYSQL_HOST"],
        port=port,
        database=os.environ["MYSQL_DATABASE"],
    )
    return create_engine(url, pool_pre_ping=True)
