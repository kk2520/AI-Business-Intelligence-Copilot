"""Convert text columns into dates, currency amounts, numbers and percentages.

Three rules guide this module:
1. The DataFrame passed in is never changed; a converted copy is returned.
2. Nothing is guessed. A value that is unclear or invalid is reported, not
   converted, and its original text is kept in an extra column.
3. Detection only suggests. Conversions happen when the caller asks for them.
"""

import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

import pandas as pd
from pandas.api import types

from src.data_loader import is_protected_code

Target = Literal["date", "currency", "number", "percentage", "text"]

DATE_ORDERS = ("day_first", "month_first")
NUMBER_STYLES = ("comma_thousands", "dot_thousands")  # 1,234.56 and 1.234,56
CURRENCIES = ("AED", "USD")

# A type is suggested when at least this share of the filled cells matches it.
MIN_MATCH_PERCENT = 80

# Floats are exact up to 15 digits; longer numbers would be silently rounded.
MAX_DIGITS = 15


class TransformError(Exception):
    """Raised when a conversion cannot be done. The message is safe to show."""


@dataclass(frozen=True)
class ColumnConversion:
    """How to convert one column.

    Leaving date_order, number_style or default_currency as None is always safe:
    values that need the missing answer are reported instead of guessed.
    """

    column: str
    target: Target
    date_order: str | None = None
    number_style: str | None = None
    default_currency: str | None = None  # For amounts without a symbol or code.


@dataclass(frozen=True)
class FormatCheck:
    """Which date order or number style a column uses, if the values prove it."""

    choice: str | None
    match_percent: float  # Share of the filled cells that fit the target type.
    note: str = ""

    @property
    def needs_choice(self) -> bool:
        return self.choice is None


@dataclass(frozen=True)
class ColumnDetection:
    """What a column appears to contain. This is a suggestion, not a decision."""

    column: str
    detected: str
    match_percent: float
    note: str = ""
    # The conversion worth offering, or None when the column is fine as it is.
    suggested_target: Target | None = None
    # True for text that is probably a quantity or amount. Analytics leaves such
    # columns out until the user converts them, so the user should be told.
    is_numeric_text: bool = False


@dataclass(frozen=True)
class ColumnReport:
    """What happened to one column. The three counts add up to the row count."""

    column: str
    target: Target
    new_columns: tuple[str, ...]
    converted: int
    blank: int
    failed: int


@dataclass(frozen=True)
class TransformResult:
    """A converted copy of the data and a full account of the changes."""

    data: pd.DataFrame
    reports: list[ColumnReport]
    failures: pd.DataFrame  # One row for every value that was not converted.
    # Columns with expected gaps because one column was split by currency.
    split_columns: tuple[str, ...]


# --------------------------------------------------------------------------
# Applying conversions
# --------------------------------------------------------------------------


def apply_conversions(
    df: pd.DataFrame, conversions: list[ColumnConversion]
) -> TransformResult:
    """Return a copy of the data with the conversions applied.

    Currency columns are replaced by one column per currency found, such as
    'Price_AED', so different currencies can never be added together. When any
    value fails, the untouched column is kept beside the result as
    '<column>_original'.

    Raises:
        TransformError: If a column is unknown or none of its values fit.
    """
    by_column = {conversion.column: conversion for conversion in conversions}
    unknown = [name for name in by_column if name not in df.columns]
    if unknown:
        raise TransformError(f"Unknown column(s): {', '.join(unknown)}.")

    new_columns: dict[str, pd.Series] = {}
    reports: list[ColumnReport] = []
    failures: list[dict[str, Any]] = []
    split_columns: list[str] = []
    taken = set(df.columns)

    for name in df.columns:
        if name not in by_column:
            new_columns[name] = df[name].copy()
            continue

        conversion = by_column[name]
        original = df[name]
        values, problems = _convert_values(original, conversion)
        filled = sum(value is not None for value in values)
        blank = len(values) - filled - len(problems)
        if problems and not filled:
            raise TransformError(
                f"No value in '{name}' could be converted. "
                f"First problem: '{original.iloc[min(problems)]}' - "
                f"{problems[min(problems)]}"
            )

        results = _build_columns(name, values, conversion.target, df.index, taken)
        if conversion.target == "currency" and len(results) > 1:
            split_columns += results
        if problems:
            results[_free_name(f"{name}_original", taken)] = original.copy()

        new_columns.update(results)
        reports.append(
            ColumnReport(
                name, conversion.target, tuple(results), filled, blank, len(problems)
            )
        )
        failures += [
            {
                "Data row": position + 1,
                "Column": name,
                "Original value": str(original.iloc[position]),
                "Reason": reason,
            }
            for position, reason in problems.items()
        ]

    return TransformResult(
        data=pd.DataFrame(new_columns, index=df.index),
        reports=reports,
        failures=pd.DataFrame(
            failures, columns=["Data row", "Column", "Original value", "Reason"]
        ),
        split_columns=tuple(split_columns),
    )


def _convert_values(
    series: pd.Series, conversion: ColumnConversion
) -> tuple[list[Any], dict[int, str]]:
    """Return converted values (None if not) and {row position: problem}."""
    parse = _get_parser(conversion)
    values: list[Any] = []
    problems: dict[int, str] = {}
    # Business columns repeat values a lot, so each distinct one is parsed once.
    # The type is part of the key because Python treats 1 and True as equal.
    known: dict[Any, tuple[Any, str]] = {}

    for position, value in enumerate(series):
        if _is_blank(value):
            values.append(None)
            continue
        key = (type(value), value)
        if key not in known:
            try:
                known[key] = (parse(value), "")
            except ValueError as error:
                known[key] = (None, str(error))
        result, problem = known[key]
        values.append(result)
        if problem:
            problems[position] = problem
    return values, problems


def _get_parser(conversion: ColumnConversion) -> Callable[[Any], Any]:
    parsers: dict[str, Callable[[Any], Any]] = {
        "date": lambda value: parse_date(value, conversion.date_order),
        "number": lambda value: parse_number(value, conversion.number_style),
        "percentage": lambda value: parse_percentage(value, conversion.number_style),
        "currency": lambda value: parse_currency(
            value, conversion.number_style, conversion.default_currency
        ),
        "text": _to_text,
    }
    return parsers[conversion.target]


def _build_columns(
    name: str, values: list[Any], target: Target, index: pd.Index, taken: set[str]
) -> dict[str, pd.Series]:
    """Turn parsed values into properly typed columns."""
    if target == "currency":
        found = [c for c in CURRENCIES if any(v is not None and v[1] == c for v in values)]
        return {
            _free_name(f"{name}_{currency}", taken): pd.Series(
                [v[0] if v is not None and v[1] == currency else None for v in values],
                index=index,
                dtype="float64",
            )
            for currency in found
        } or {name: pd.Series(values, index=index, dtype="float64")}

    if target == "date":
        series = pd.Series(values, index=index, dtype="datetime64[us]")
    elif target == "text":
        series = pd.Series(values, index=index, dtype="str")
    elif target == "number" and values and all(type(v) is int for v in values):
        series = pd.Series(values, index=index, dtype="int64")
    else:
        series = pd.Series(values, index=index, dtype="float64")
    return {name: series}


def _free_name(name: str, taken: set[str]) -> str:
    """Return a column name that does not overwrite an existing column."""
    candidate = name
    number = 2
    while candidate in taken:
        candidate = f"{name}_{number}"
        number += 1
    taken.add(candidate)
    return candidate


# --------------------------------------------------------------------------
# Parsing single values. Each parser raises ValueError with a readable reason.
# --------------------------------------------------------------------------

_TIME = (
    r"(?:(?:T|\s+)(?P<hour>\d{1,2}):(?P<minute>\d{2})"
    r"(?::(?P<second>\d{2})(?:\.(?P<fraction>\d{1,6}))?)?(?:\s*(?P<half>[AP]M))?)?"
)
_YEAR_FIRST = re.compile(
    r"(?P<year>\d{4})(?P<sep>[-/.])(?P<month>\d{1,2})(?P=sep)(?P<day>\d{1,2})" + _TIME,
    re.IGNORECASE,
)
_YEAR_LAST = re.compile(
    r"(?P<first>\d{1,2})(?P<sep>[-/.])(?P<second_part>\d{1,2})(?P=sep)"
    r"(?P<year>\d{4}|\d{2})" + _TIME,
    re.IGNORECASE,
)
_DAY_MONTH_NAME = re.compile(
    r"(?P<day>\d{1,2})(?:st|nd|rd|th)?[\s/-]*(?P<name>[a-z]{3,9})\.?,?[\s/-]*"
    r"(?P<year>\d{4}|\d{2})" + _TIME,
    re.IGNORECASE,
)
_MONTH_NAME_DAY = re.compile(
    r"(?P<name>[a-z]{3,9})\.?[\s/-]*(?P<day>\d{1,2})(?:st|nd|rd|th)?(?:,\s*|[\s/-]+)"
    r"(?P<year>\d{4}|\d{2})" + _TIME,
    re.IGNORECASE,
)

_MONTH_NAMES = (
    "january february march april may june july august september october "
    "november december"
).split()
_MONTHS = {name: number for number, name in enumerate(_MONTH_NAMES, start=1)}
_MONTHS |= {name[:3]: number for name, number in _MONTHS.items()} | {"sept": 9}


def parse_date(value: Any, date_order: str | None = None) -> datetime:
    """Parse a date such as 2026-04-03, 03/04/2026 or 3 April 2026.

    With date_order=None, dates that fit both orders are refused.
    """
    if isinstance(value, datetime):
        return value  # Excel can mix real dates and text in one column.
    if not isinstance(value, str):
        raise ValueError("Not a date")
    text = _tidy(value)

    if match := _YEAR_FIRST.fullmatch(text):
        return _make_date(match, int(match["month"]), int(match["day"]))

    if match := _DAY_MONTH_NAME.fullmatch(text) or _MONTH_NAME_DAY.fullmatch(text):
        month = _MONTHS.get(match["name"].lower())
        if month is None:
            raise ValueError("Unknown month name")
        return _make_date(match, month, int(match["day"]))

    if match := _YEAR_LAST.fullmatch(text):
        first, second = int(match["first"]), int(match["second_part"])
        if date_order == "day_first":
            return _make_date(match, month=second, day=first)
        if date_order == "month_first":
            return _make_date(match, month=first, day=second)
        if first <= 12 and second <= 12 and first != second:
            raise ValueError("Ambiguous date: the day and month order is not known")
        if first > 12:
            return _make_date(match, month=second, day=first)
        return _make_date(match, month=first, day=second)

    raise ValueError("Not a supported date format")


def _make_date(match: re.Match, month: int, day: int) -> datetime:
    year = int(match["year"])
    if len(match["year"]) == 2:
        # The usual convention (also used by Python): 00-68 is 2000-2068.
        year += 2000 if year <= 68 else 1900
    elif year < 1000:
        raise ValueError("Not a valid calendar date")

    hour = int(match["hour"] or 0)
    if match["half"]:
        if not 1 <= hour <= 12:
            raise ValueError("Not a valid time")
        hour = hour % 12 + (12 if match["half"].upper() == "PM" else 0)
    try:
        return datetime(
            year,
            month,
            day,
            hour,
            int(match["minute"] or 0),
            int(match["second"] or 0),
            int((match["fraction"] or "").ljust(6, "0")),
        )
    except ValueError:
        raise ValueError("Not a valid calendar date") from None


_PLAIN_NUMBER = {
    "comma_thousands": re.compile(r"(\d{1,3}(,\d{3})+|\d+)(\.\d+)?|\.\d+"),
    "dot_thousands": re.compile(r"(\d{1,3}(\.\d{3})+|\d+)(,\d+)?|,\d+"),
}


def parse_number(value: Any, number_style: str | None = None) -> int | float:
    """Parse numeric text such as 1,234.56, -5 or (500).

    With number_style=None, text that means different numbers in the two styles
    (1,234 or 1.234) is refused.
    """
    number = _parse_decimal(value, number_style)
    # Keep whole numbers whole, so a quantity of 5 does not become 5.0.
    return int(number) if number.as_tuple().exponent >= 0 else float(number)


def parse_percentage(value: Any, number_style: str | None = None) -> float:
    """Parse a percentage as a fraction: '12.5%' becomes 0.125, as in Excel."""
    text = _tidy(value) if isinstance(value, str) else ""
    # The sign is required: a bare 0.5 could mean 0.5% or 50%.
    negative, inner = _split_sign(text)
    if not inner.endswith("%"):
        raise ValueError("No % sign, so the scale is not known")
    number = _parse_decimal(inner[:-1].strip(), number_style)
    return float((-number if negative else number) / 100)


_CURRENCY_MARKERS = {
    "aed": "AED",
    "dh": "AED",
    "dhs": "AED",
    "dirham": "AED",
    "dirhams": "AED",
    "د.إ": "AED",
    "usd": "USD",
    "us$": "USD",
    "$": "USD",
}
_AMOUNT = re.compile(r"(?P<before>[^\d(.,-]*)(?P<number>[\d(.,-].*?)(?P<after>[^\d).,]*)")


def parse_currency(
    value: Any, number_style: str | None = None, default_currency: str | None = None
) -> tuple[float, str]:
    """Parse an amount and return it with its currency code (AED or USD).

    An amount without a symbol or code is refused unless default_currency is set.
    """
    if not isinstance(value, str):
        amount = _parse_decimal(value, number_style)
        return float(amount), _require_currency(default_currency)

    negative, text = _split_sign(_tidy(value))
    # The dots in "Dhs." and in the Arabic symbol are not decimal points:
    # "Dhs.50" means 50, not 0.50.
    text = re.sub(r"د\.إ\.?|\bdhs?\.", " aed ", text, flags=re.IGNORECASE).strip()
    match = _AMOUNT.fullmatch(text)
    if not match:
        raise ValueError("Not a currency amount")

    currencies = set()
    for marker in (match["before"], match["after"]):
        marker = marker.strip().lower()
        if marker:
            if marker not in _CURRENCY_MARKERS:
                raise ValueError(f"Unsupported currency or text: '{marker}'")
            currencies.add(_CURRENCY_MARKERS[marker])
    if len(currencies) > 1:
        raise ValueError("More than one currency in the same value")

    number_text = match["number"].strip()
    if negative and number_text.startswith(("-", "(")):
        raise ValueError("Not a valid number")
    amount = _parse_decimal(number_text, number_style)
    code = currencies.pop() if currencies else _require_currency(default_currency)
    return float(-amount if negative else amount), code


def _require_currency(default_currency: str | None) -> str:
    if default_currency is None:
        raise ValueError("No currency shown")
    if default_currency not in CURRENCIES:
        raise ValueError(f"Unsupported currency: '{default_currency}'")
    return default_currency


def _parse_decimal(value: Any, number_style: str | None) -> Decimal:
    """Parse a number exactly, before it becomes a float."""
    if types.is_number(value) and not types.is_bool(value):
        number = Decimal(str(value))
        if not number.is_finite():
            raise ValueError("Not a valid number")
        return number.to_integral_value() if number == number.to_integral_value() else number
    if not isinstance(value, str):
        raise ValueError("Not a number")

    negative, text = _split_sign(_tidy(value))
    results = {
        style: Decimal(_normalize_number(text, style))
        for style, pattern in _PLAIN_NUMBER.items()
        if pattern.fullmatch(text) and number_style in (None, style)
    }
    if not results:
        raise ValueError("Not a valid number")
    if len(set(results.values())) > 1:
        raise ValueError("Ambiguous number: the thousands separator is not known")

    number = next(iter(results.values()))
    if len(number.as_tuple().digits) > MAX_DIGITS:
        raise ValueError(f"More than {MAX_DIGITS} digits; converting would lose accuracy")
    return -number if negative else number


def _normalize_number(text: str, style: str) -> str:
    if style == "dot_thousands":
        return text.replace(".", "").replace(",", ".")
    return text.replace(",", "")


def _split_sign(text: str) -> tuple[bool, str]:
    """Separate a leading minus or accounting parentheses from the rest."""
    if text.startswith("(") and text.endswith(")"):
        inner = text[1:-1].strip()
        # "(-5)" is unclear, so it is left for the number check to refuse.
        return (True, inner) if not inner.startswith(("-", "(")) else (False, text)
    if text.startswith("-") and not text[1:].lstrip().startswith(("-", "(")):
        return True, text[1:].strip()
    return False, text


def _to_text(value: Any) -> str:
    """Turn a value into text; 123.0 becomes '123' because IDs are whole."""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _tidy(text: str) -> str:
    """Remove invisible characters that spreadsheets and Arabic text often add."""
    if text.isascii():
        return text.strip()  # Nothing special to remove; this keeps it fast.
    text = re.sub("[\u200e\u200f\u202a-\u202e\u2066-\u2069]", "", text)
    return text.replace("\u00a0", " ").replace("\u202f", " ").replace("\u2212", "-").strip()


def _is_blank(value: Any) -> bool:
    return bool(pd.isna(value)) or (isinstance(value, str) and not _tidy(value))


# --------------------------------------------------------------------------
# Detection
# --------------------------------------------------------------------------

# Words that turn the word before them into its ID, as in "Customer No".
ID_SUFFIXES = {
    "id", "identifier", "no", "nr", "num", "number", "code", "key", "ref", "reference",
}  # fmt: skip
# Words that show an ID or code, but not of what: a customer's phone number is a
# code, yet it is not the customer ID. "Num" alone often means a count, so it is only
# an ID after a word such as "Order" (see column_roles.py).
_ID_LAST_WORDS = (ID_SUFFIXES - {"num"}) | {
    "ids", "codes", "sku", "zip", "postcode", "zipcode", "pincode", "phone", "mobile",
    "barcode", "ean", "upc", "iban", "postal", "serial",
}  # fmt: skip
_CODE_VALUE = re.compile(r"\+?[A-Za-z0-9][A-Za-z0-9_-]*")
_MIXED_CODE = re.compile(r"(?=.*\d)(?=.*[A-Za-z])[A-Za-z0-9]+(?:[_-][A-Za-z0-9]+)*")
# Zero-padded text of up to four digits (05, 0150) could be a quantity. Longer
# ones (00123), phone numbers and very long numbers are codes.
_CLEAR_CODE = re.compile(r"0\d{4,}|\+\d{8,}|\d{16,}")
# Invoice numbers often mix 489434 with C489434 (a cancellation). Longer prefixes are
# not accepted because they may be currencies (GBP1500, Rs1500), and neither is R,
# the sign of the South African rand.
_PREFIXED_CODE = re.compile(r"(?![Rr])[A-Za-z][-_]?(\d{4,})")
_CURRENCY_HINT = re.compile(r"aed|dhs?|dirham|usd|\$|د\.إ", re.IGNORECASE)
_DIGITS_ONLY = re.compile(r"\+?\d+")


def detect_column_types(df: pd.DataFrame) -> list[ColumnDetection]:
    """Describe what each column appears to contain, without changing it."""
    return [_detect_column(str(name), df[name]) for name in df.columns]


def find_format(series: pd.Series, target: Target) -> FormatCheck:
    """Find the date order or number style that the values of a column prove.

    The choice is None when the values fit both formats with different results,
    or when some values only fit one format and some only fit the other.
    """
    return _check_format(_count_values(series), target)


def _check_format(values: Counter, target: Target) -> FormatCheck:
    if target == "text" or not values:
        return FormatCheck(choice="", match_percent=100)

    options, label = _FORMATS.get(target, (NUMBER_STYLES, "number style"))
    parse = _DETECTION_PARSERS[target]
    fits_first = fits_second = fits_either = different = 0
    for value, count in values.items():
        first, second = (_try_parse(parse, value, option) for option in options)
        fits_first += count * (first is not None)
        fits_second += count * (second is not None)
        fits_either += count * (first is not None or second is not None)
        different += count * (None not in (first, second) and first != second)

    percent = 100 / values.total()
    # A format is contradicted when some values only fit the other one.
    if fits_first < fits_either and fits_second < fits_either:
        note = f"Mixed {label}: values contradict each other"
        return FormatCheck(None, fits_either * percent, note)
    if fits_first == fits_second and different:
        note = f"Ambiguous {label}: please choose"
        return FormatCheck(None, fits_either * percent, note)
    choice = options[0] if fits_first == fits_either else options[1]
    return FormatCheck(choice, fits_either * percent)


_FORMATS = {"date": (DATE_ORDERS, "day/month order")}
_DETECTION_PARSERS: dict[str, Callable[[Any, str], Any]] = {
    "date": parse_date,
    "number": parse_number,
    "percentage": parse_percentage,
    # The currency itself does not matter when comparing number styles.
    "currency": lambda value, style: parse_currency(value, style, "USD"),
}


def _count_values(series: pd.Series) -> Counter:
    counts = Counter(series.dropna())
    return Counter({v: count for v, count in counts.items() if not _is_blank(v)})


def _might_match(values: Counter, target: Target) -> bool:
    """Quickly rule out a type from a sample, so large text columns stay fast.

    Columns that pass are still checked in full, so a rare value that reveals an
    ambiguous or mixed format is never missed.
    """
    step = max(1, len(values) // 500)
    sample = list(values)[::step]
    options, _ = _FORMATS.get(target, (NUMBER_STYLES, ""))
    parse = _DETECTION_PARSERS[target]
    matched = sum(
        any(_try_parse(parse, value, option) is not None for option in options)
        for value in sample
    )
    return 100 * matched / len(sample) >= MIN_MATCH_PERCENT / 2


def _try_parse(parse: Callable[[Any, str], Any], value: Any, option: str) -> Any:
    try:
        return parse(value, option)
    except ValueError:
        return None


def _detect_column(name: str, series: pd.Series) -> ColumnDetection:
    values = _count_values(series)
    if not values:
        return ColumnDetection(name, "Empty", 100)
    if types.is_datetime64_any_dtype(series):
        return ColumnDetection(name, "Date", 100)
    if types.is_bool_dtype(series):
        return ColumnDetection(name, "True/False", 100)
    if types.is_numeric_dtype(series):
        if has_id_name(name) and all(float(value).is_integer() for value in values):
            return ColumnDetection(
                name, "Identifier", 100, "Stored as a number; text is safer", "text"
            )
        return ColumnDetection(name, "Number", 100)

    codes = _match_percent(values, lambda value: _looks_like_code(value, name))
    if codes >= MIN_MATCH_PERCENT:
        if _could_be_quantity(name, values):
            note = "Kept as text; convert to number if this is a quantity"
            return ColumnDetection(
                name, "Identifier", codes, note, is_numeric_text=True
            )
        return ColumnDetection(name, "Identifier", codes, "Kept as text")
    digits = _match_percent(values, _is_digits)
    if digits >= MIN_MATCH_PERCENT and any(
        _is_digits(value) and _CLEAR_CODE.fullmatch(value.strip()) for value in values
    ):
        # One value like 00123 shows that 45678 in the same column is a code too.
        return ColumnDetection(name, "Identifier", digits, "Kept as text")

    if code := _find_code_among_numbers(values):
        note = f"Mixes numbers with codes such as {code}"
        return ColumnDetection(name, "Identifier", 100, note)

    has_currency = any(
        isinstance(value, str) and _CURRENCY_HINT.search(value) for value in values
    )
    # Order matters: '5%' and '$5' must be recognised before plain numbers.
    candidates: list[tuple[str, Target]] = [("Percentage", "percentage")]
    if has_currency:
        candidates.append(("Currency", "currency"))
    candidates += [("Date", "date"), ("Number", "number")]

    for label, target in candidates:
        if not _might_match(values, target):
            continue
        check = _check_format(values, target)
        if check.match_percent >= MIN_MATCH_PERCENT:
            note = check.note
            if target == "currency":
                currencies = _describe_currencies(values, check.choice)
                note = "; ".join(filter(None, [note, currencies]))
            return ColumnDetection(
                name,
                label,
                check.match_percent,
                note,
                target,
                is_numeric_text=target != "date",
            )
    return ColumnDetection(name, "Text", 100)


def _is_digits(value: Any) -> bool:
    return isinstance(value, str) and bool(_DIGITS_ONLY.fullmatch(value.strip()))


def _could_be_quantity(name: str, values: Counter) -> bool:
    """Return True for short zero-padded digits in a column not named like an ID."""
    return not has_id_name(name) and all(
        _is_digits(value) and not _CLEAR_CODE.fullmatch(value.strip())
        for value in values
    )


def _find_code_among_numbers(values: Counter) -> str | None:
    """Return a code such as C489434 if the column mixes such codes with numbers.

    Every value must have the same number of digits, as invoice numbers do. Amounts
    and quantities usually differ in length. When in doubt the answer is None, so
    the user is still told that the column looks numeric.
    """
    example = None
    lengths = set()
    for value in values:
        text = str(value).strip()
        if types.is_integer(value) or _is_digits(value):
            lengths.add(len(text))
        elif isinstance(value, str) and (match := _PREFIXED_CODE.fullmatch(text)):
            lengths.add(len(match.group(1)))
            example = example or text
        else:
            return None
    return example if len(lengths) == 1 else None


def _match_percent(values: Counter, matches: Callable[[Any], bool]) -> float:
    matched = sum(count for value, count in values.items() if matches(value))
    return 100 * matched / values.total()


def _looks_like_code(value: Any, column_name: str) -> bool:
    if not isinstance(value, str):
        return has_id_name(column_name) and types.is_integer(value)
    text = value.strip()
    if _DIGITS_ONLY.fullmatch(text):
        # The loader only leaves plain digits as text to protect codes (00123).
        # With other junk in the column, digits need an ID-like column name.
        return has_id_name(column_name) or is_protected_code(text)
    if has_id_name(column_name) and _CODE_VALUE.fullmatch(text):
        return any(character.isdigit() for character in text)
    return bool(_MIXED_CODE.fullmatch(text)) and not (
        _has_known_currency(text) or _try_parse(parse_date, text, "day_first")
    )


def has_id_name(name: str) -> bool:
    """Return True for names like customer_id, CustomerID, SKU or Order No."""
    words = split_words(name)
    return bool(words) and (words[-1] in _ID_LAST_WORDS or words[0] == "id")


def split_words(name: str) -> list[str]:
    """Split 'OrderDate', 'order_date' and 'Order Date' into the same words."""
    return [w.lower() for w in re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+", str(name))]


def _has_known_currency(text: str) -> bool:
    try:
        parse_currency(text, "comma_thousands")
        return True
    except ValueError:
        return _try_parse(parse_currency, text, "dot_thousands") is not None


def _describe_currencies(values: Counter, number_style: str | None) -> str:
    """Summarize the currencies found, such as '120 AED, 4 no currency shown'."""
    counts: Counter = Counter()
    styles = (number_style,) if number_style else NUMBER_STYLES
    for value, count in values.items():
        for style in styles:
            if marked := _try_parse(parse_currency, value, style):
                counts[marked[1]] += count
                break
            if _try_parse(parse_number, value, style) is not None:
                counts["no currency shown"] += count
                break
    return ", ".join(f"{count:,} {label}" for label, count in counts.most_common())
