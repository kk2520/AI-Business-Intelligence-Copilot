"""Work out which column holds the date, the revenue, the customer and so on.

A column is only suggested when its name AND its data type fit the role. When
several columns fit equally well, nothing is chosen and the user decides.
Nothing here depends on a particular dataset.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

import numpy as np
import pandas as pd
from pandas.api import types

from src.transformer import CURRENCIES, ID_SUFFIXES, has_id_name, split_words

Role = Literal[
    "date",
    "amount",
    "quantity",
    "unit_price",
    "order",
    "customer",
    "category",
    "country",
    "product",
    "cost",
    "unit_cost",
    "budget",
]
Kind = Literal["date", "money", "number", "id", "text"]


@dataclass(frozen=True)
class ColumnRoles:
    """The column used for each role, or None when there is none.

    The two money roles hold several columns when one amount was split by
    currency, such as ('Price_AED', 'Price_USD').
    """

    date: str | None = None
    amount: tuple[str, ...] = ()
    quantity: str | None = None
    unit_price: tuple[str, ...] = ()
    order: str | None = None
    customer: str | None = None
    category: str | None = None
    country: str | None = None
    product: str | None = None
    cost: tuple[str, ...] = ()
    unit_cost: tuple[str, ...] = ()
    budget: tuple[str, ...] = ()


@dataclass(frozen=True)
class RoleSuggestion:
    """The suggested column(s) for one role; empty when there is no clear match."""

    columns: tuple[str, ...] = ()
    note: str = ""  # Why nothing was chosen, when the reason is worth showing.


@dataclass(frozen=True)
class _Rule:
    kind: Kind
    phrases: tuple[str, ...]  # What the column name should end with.
    excluded: frozenset[str] = frozenset()  # Words that rule a column out.


_NOT_REVENUE = frozenset(
    "tax vat cost costs discount discounts profit margin shipping freight fee fees "
    "refund refunds budget target forecast average avg percent percentage pct rate "
    "ratio growth quantity qty units count number commission".split()
)
_NOT_COST = frozenset(
    "budget target forecast average avg percent percentage pct rate ratio "
    "variance".split()
)
_RULES: dict[Role, _Rule] = {
    "date": _Rule(
        "date",
        ("date", "datetime", "timestamp", "order date", "invoice date", "sale date",
         "sales date", "purchase date", "transaction date"),
    ),
    "amount": _Rule(
        "money",
        ("revenue", "sales", "turnover", "total", "amount", "total price",
         "extended price"),
        _NOT_REVENUE,
    ),
    "quantity": _Rule(
        "number", ("quantity", "qty", "units", "units sold", "quantity sold", "qty sold")
    ),
    "unit_price": _Rule(
        "money",
        ("unit price", "price", "price per unit", "price each"),
        _NOT_REVENUE | {"total", "extended"},
    ),
    # Singular only: a column called "Orders" usually holds a count, not an ID.
    "order": _Rule("id", ("order", "invoice", "transaction", "receipt")),
    "customer": _Rule("id", ("customer", "client", "buyer")),
    "category": _Rule("text", ("category", "department", "segment")),
    "country": _Rule("text", ("country", "market")),
    "product": _Rule("text", ("product", "item", "description")),
    # A column called just "Cost" could be per unit or per line, so it is not listed:
    # the user has to choose.
    "cost": _Rule(
        "money",
        ("total cost", "cogs", "cost of goods sold", "cost of sales", "line cost",
         "expense", "expenses"),
        _NOT_COST,
    ),
    "unit_cost": _Rule(
        "money", ("unit cost", "cost price", "cost per unit", "cost each"), _NOT_COST
    ),
    "budget": _Rule(
        "money",
        ("budget", "budget amount", "budgeted revenue", "revenue budget",
         "sales budget", "revenue target", "sales target"),
        frozenset({"cost", "costs", "expense", "expenses", "variance"}),
    ),
}  # fmt: skip
ROLES: tuple[Role, ...] = tuple(_RULES)

_KEPT_ORIGINAL = re.compile(r"_original(_\d+)?$", re.IGNORECASE)
_CURRENCY_SUFFIX = re.compile(
    rf"[\s_(-]+({'|'.join(CURRENCIES)})\)?(?:_\d+)?$", re.IGNORECASE
)


def suggest_roles(
    df: pd.DataFrame, ignored: Iterable[str] = ()
) -> dict[Role, RoleSuggestion]:
    """Suggest the column(s) for every role.

    Args:
        ignored: Columns that must not be used, such as converted percentages.
    """
    skip = set(ignored)
    names = [n for n in df.columns if n not in skip and not _KEPT_ORIGINAL.search(n)]
    return {role: _suggest(df[names], rule) for role, rule in _RULES.items()}


def build_roles(columns: dict[Role, tuple[str, ...]]) -> ColumnRoles:
    """Turn the chosen columns of each role into a ColumnRoles object."""
    return ColumnRoles(
        **{
            role: chosen
            if _RULES[role].kind == "money"
            else (chosen[0] if chosen else None)
            for role, chosen in columns.items()
        }
    )


def get_role_options(df: pd.DataFrame, role: Role) -> list[tuple[str, ...]]:
    """Return every column (or currency group) whose type allows the role.

    Names are not checked, so the user can choose columns that the rules do not
    recognise, for example names in another language.
    """
    kind = _RULES[role].kind
    if kind == "text":
        kind = "id"  # Numeric codes and years are valid groups when the user says so.
    names = [name for name in df.columns if _has_kind(df[name], kind)]
    return _group_currencies(names) if kind == "money" else [(name,) for name in names]


def get_currency(column: str) -> str | None:
    """Return the currency in a name such as 'Price_AED', or None if unknown."""
    match = _CURRENCY_SUFFIX.search(column)
    return match.group(1).upper() if match else None


def is_whole_number_column(series: pd.Series) -> bool:
    """Return True for numbers without decimals, which could be IDs."""
    if types.is_bool_dtype(series) or not types.is_numeric_dtype(series):
        return False
    values = series.dropna()
    return len(values) > 0 and bool((np.mod(values, 1) == 0).all())


def get_id_columns(df: pd.DataFrame) -> list[str]:
    """Return whole-number columns named like an ID, such as 'Customer ID'.

    Adding up or averaging such numbers has no meaning.
    """
    return [
        name
        for name in df.columns
        if has_id_name(name) and is_whole_number_column(df[name])
    ]


def _suggest(df: pd.DataFrame, rule: _Rule) -> RoleSuggestion:
    scores = {name: _score_name(name, rule) for name in df.columns}
    named = [name for name in df.columns if scores[name]]
    usable = [name for name in named if _has_kind(df[name], rule.kind)]
    options = (
        _group_currencies(usable)
        if rule.kind == "money"
        else [(name,) for name in usable]
    )
    if options:
        best = max(scores[option[0]] for option in options)
        winners = [option for option in options if scores[option[0]] == best]
        if len(winners) == 1:
            return RoleSuggestion(winners[0])
        found = ", ".join(" / ".join(option) for option in winners)
        return RoleSuggestion(note=f"Several columns fit: {found}. Please choose one.")

    # A fitting name with text inside usually means it still needs converting.
    text = [name for name in named if types.is_string_dtype(df[name].dropna())]
    if text and rule.kind in ("date", "money", "number"):
        return RoleSuggestion(
            note=f"{', '.join(text)} is stored as text. Convert it in the "
            "Convert types tab to use it here."
        )
    return RoleSuggestion()


def _score_name(name: str, rule: _Rule) -> int:
    """Rate how well a name fits: 4 exact, 3 descriptive, 2 or 1 partial, 0 no fit."""
    if "%" in name:
        return 0
    words = split_words(_CURRENCY_SUFFIX.sub("", name))
    if not words or rule.excluded & set(words):
        return 0
    if " ".join(words) in rule.phrases:
        return 4

    # IDs may follow the keyword (Order ID); for text, a name is better than an ID.
    has_id_word = len(words) > 1 and words[-1] in ID_SUFFIXES
    has_name_word = len(words) > 1 and words[-1] == "name"
    if has_id_word or has_name_word:
        if rule.kind not in ("id", "text"):
            return 0
        words = words[:-1]
    text = " ".join(words)
    is_exact = text in rule.phrases
    if not is_exact and not text.endswith(tuple(f" {p}" for p in rule.phrases)):
        return 0
    is_preferred = has_id_word if rule.kind == "id" else has_name_word
    if is_exact and is_preferred:
        # "Customer ID" must beat "Customer", which often holds a name.
        return 5 if rule.kind == "id" else 3
    return 2 if is_exact or not (has_id_word or has_name_word) else 1


def _has_kind(series: pd.Series, kind: Kind) -> bool:
    if series.isna().all():
        return False
    if kind == "date":
        return types.is_datetime64_any_dtype(series)
    if kind in ("money", "number"):
        return types.is_numeric_dtype(series) and not types.is_bool_dtype(series)
    if types.is_datetime64_any_dtype(series):
        return False
    is_text = not types.is_numeric_dtype(series) and not types.is_bool_dtype(series)
    return is_text or (kind == "id" and is_whole_number_column(series))


def _group_currencies(names: list[str]) -> list[tuple[str, ...]]:
    """Group columns that differ only by currency, such as Price_AED, Price_USD."""
    groups: dict[tuple[str, bool], list[str]] = {}
    for name in names:
        currency = get_currency(name)
        base = _CURRENCY_SUFFIX.sub("", name) if currency else name
        same_base = groups.setdefault((base, currency is not None), [])
        if currency in [get_currency(other) for other in same_base]:
            groups[(name, True)] = [name]  # Same currency twice: keep them apart.
        else:
            same_base.append(name)
    return [tuple(group) for group in groups.values()]
