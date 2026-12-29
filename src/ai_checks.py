"""Check that every number in an answer comes from a calculation.

This is a safety net, not a proof: it finds figures that appear in no result, but it
cannot tell whether a correct figure is described correctly.
"""

import re
from collections.abc import Iterable
from typing import Any

# 1,234.5 | 12.5% | 1.65M | 3 thousand. Letters before the number (Q4, A85123) mean a name.
_NUMBER = re.compile(
    r"(?<![\w.,/-])([-−]?)(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?\s?"
    r"(%|(?:percent|thousand|million|billion|k|m|bn)\b)?(?![\w/]|-\d)",
    re.IGNORECASE,
)
_SCALES = {
    "k": 1e3, "thousand": 1e3, "m": 1e6, "million": 1e6, "bn": 1e9, "billion": 1e9,
}  # fmt: skip
_DATE_TEXT = re.compile(
    r"\d{4}-\d{2}(-\d{2})?"
    r"|\b\d{1,2} (?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?(?: \d{4})?"
    r"|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.? \d{1,2}(?:, \d{4})?\b",
    re.IGNORECASE,
)
_SMALL = 12  # "top 3", "2 periods", list numbers and months are not business figures.


def find_unsupported_numbers(answer: str, evidence: Iterable[Any]) -> list[str]:
    """Return the numbers in the answer that match nothing in the evidence.

    Args:
        evidence: Tool results and the question; nested dicts, lists and text are fine.
    """
    known = set()
    for item in evidence:
        _collect(item, known)
    unsupported = []
    for match in _NUMBER.finditer(_DATE_TEXT.sub(" ", answer)):
        sign, whole, fraction, unit = match.groups()
        decimals = len(fraction or "") - 1 if fraction else 0
        value = float(whole.replace(",", "") + (fraction or ""))
        unit = (unit or "").lower()
        if not unit and not fraction and (value <= _SMALL or 1900 <= value <= 2100):
            continue
        if not _is_known(value, decimals, unit, known):
            unsupported.append(match.group(0).strip())
    return list(dict.fromkeys(unsupported))


def _is_known(value: float, decimals: int, unit: str, known: set[float]) -> bool:
    scales = [1 / _SCALES[unit]] if unit in _SCALES else [1]
    if unit in ("%", "percent"):
        scales = [1, 100]  # Shares are stored as fractions, changes as percentages.
    tolerance = 0.5 * 10**-decimals + 1e-9
    # The sign is ignored: "fell by 300" describes a change of -300.
    return any(abs(abs(k) * scale - value) <= tolerance for k in known for scale in scales)


def _collect(item: Any, known: set[float]) -> None:
    if isinstance(item, bool) or item is None:
        return
    if isinstance(item, int | float):
        known.add(float(item))
    elif isinstance(item, str):
        for match in _NUMBER.finditer(item):
            unit = (match.group(4) or "").lower()
            value = float(match.group(2).replace(",", "") + (match.group(3) or ""))
            known.add(value * _SCALES.get(unit, 1))
    elif isinstance(item, dict):
        for value in item.values():
            _collect(value, known)
    elif isinstance(item, list | tuple):
        for value in item:
            _collect(value, known)
