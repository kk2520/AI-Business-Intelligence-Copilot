"""KPI formulas, filters, trends and period comparison.

Every KPI is defined once, in calculate_by_group(). Cards, trends and charts all
use it, so they can never disagree. This module knows nothing about Streamlit,
and it never changes the DataFrame passed in.

How the steps fit together:
1. prepare_data() reads the chosen columns of the COMPLETE dataset and decides
   which orders count. Filters come later, so they cannot reclassify an order.
2. get_filter_mask() says which rows the user selected.
3. The calculate_... functions work on the selected rows.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Literal

import numpy as np
import pandas as pd

from src.analytics import MISSING_LABEL, Aggregation
from src.column_roles import ColumnRoles, get_currency

KpiKey = Literal[
    "revenue",
    "orders",
    "average_order_value",
    "customers",
    "units_sold",
    "metric",
    "gross_revenue",
    "returns_value",
    "cost",
    "gross_profit",
    "gross_margin",
    "budget",
]
BUSINESS_KPIS: tuple[KpiKey, ...] = (
    "revenue",
    "orders",
    "average_order_value",
    "customers",
    "units_sold",
)

# Adding decimals leaves tiny errors such as -0.00000000001. Totals are rounded to
# this many places before an order is judged to be negative.
TOTAL_DECIMALS = 6


@dataclass(frozen=True)
class Kpi:
    """One KPI. When value is None, reason explains why."""

    key: KpiKey
    value: float | None
    source: str = ""
    reason: str = ""


@dataclass(frozen=True)
class AmountCoverage:
    """How many rows have an amount in the selected currency."""

    rows: int
    with_amount: int
    only_other_currency: int
    without_amount: int


# --------------------------------------------------------------------------
# Preparing the complete dataset
# --------------------------------------------------------------------------


def get_currencies(roles: ColumnRoles) -> tuple[str | None, ...]:
    """Return the currencies revenue is available in; None means unknown."""
    columns = roles.amount or (roles.unit_price if roles.quantity else ())
    return tuple(get_currency(column) for column in columns)


def get_revenue_source(roles: ColumnRoles, currency: str | None) -> str:
    """Describe where revenue comes from, such as 'Quantity × Price_AED'."""
    for column in roles.amount or roles.unit_price:
        if get_currency(column) == currency:
            return column if roles.amount else f"{roles.quantity} × {column}"
    return ""


def prepare_data(
    df: pd.DataFrame,
    roles: ColumnRoles,
    currency: str | None = None,
    metric_column: str | None = None,
    ignored_ids: tuple[str, ...] = (),
) -> pd.DataFrame:
    """Return the values the KPIs need, one row for each row of the complete data.

    Pass the complete dataset, not a filtered one: an order counts or not based
    on its full total in every currency.

    The result only has the columns that the roles allow: date, order, customer,
    quantity, amount, metric, cost, budget. 'order' and 'customer' hold codes instead
    of IDs.
    'counts_as_order' is False for orders with a negative total (returns).

    Args:
        currency: The currency to use for 'amount'. Others are never added to it.
        ignored_ids: IDs that are placeholders, such as 'Unknown' after cleaning.
    """
    data = pd.DataFrame(index=df.index)
    if roles.date:
        data["date"] = df[roles.date]
    if roles.customer:
        data["customer"] = _to_codes(df[roles.customer], ignored_ids)
    if roles.quantity:
        data["quantity"] = _to_numbers(df[roles.quantity])
    if metric_column:
        data["metric"] = _to_numbers(df[metric_column])

    amounts = _get_amounts(df, roles)
    if currency in amounts:
        data["amount"] = amounts[currency]
        has_any_amount = pd.DataFrame(amounts).notna().any(axis=1)
        data["amount_is_unknown"] = ~has_any_amount
    costs = _get_money(df, roles.cost, roles.quantity, roles.unit_cost)
    if currency in costs:
        data["cost"] = costs[currency]
    budgets = _get_money(df, roles.budget)
    if currency in budgets:
        data["budget"] = budgets[currency]
    if roles.order:
        data["order"] = _to_codes(df[roles.order], ignored_ids)
        data["counts_as_order"] = _find_counted_orders(data["order"], amounts)
    return data


def _get_amounts(
    df: pd.DataFrame, roles: ColumnRoles
) -> dict[str | None, pd.Series]:
    """Return the revenue of every row, separately for each currency."""
    return _get_money(df, roles.amount, roles.quantity, roles.unit_price)


def _get_money(
    df: pd.DataFrame,
    totals: tuple[str, ...],
    quantity_column: str | None = None,
    per_unit: tuple[str, ...] = (),
) -> dict[str | None, pd.Series]:
    """Return line totals per currency, from totals or from quantity x unit value."""
    if totals:
        return {get_currency(c): _to_numbers(df[c]) for c in totals}
    if quantity_column and per_unit:
        quantity = _to_numbers(df[quantity_column])
        return {get_currency(c): quantity * _to_numbers(df[c]) for c in per_unit}
    return {}


def _find_counted_orders(
    orders: pd.Series, amounts: dict[str | None, pd.Series]
) -> pd.Series:
    """Return True for rows whose order is not a return.

    An order is a return when its total is negative in at least one currency and
    positive in none. Currencies are judged separately and never added together.
    An order with a zero total still counts.
    """
    is_negative = pd.Series(False, index=orders.index)
    is_positive = pd.Series(False, index=orders.index)
    for values in amounts.values():
        totals = values.groupby(orders).sum().round(TOTAL_DECIMALS)
        order_total = orders.map(totals)
        is_negative |= order_total < 0
        is_positive |= order_total > 0
    return orders.notna() & ~(is_negative & ~is_positive)


def _to_numbers(series: pd.Series) -> pd.Series:
    """Return decimals, with infinite values treated as missing."""
    values = series.astype("float64")
    return values.where(np.isfinite(values))


def _to_codes(series: pd.Series, ignored: tuple[str, ...]) -> pd.Series:
    """Replace each distinct ID with a number, which is much faster to count.

    Blank and ignored IDs become missing; spaces around an ID do not matter.
    """

    def clean(value: Any) -> Any:
        if isinstance(value, str):
            value = value.strip()
            return None if not value or value in ignored else value
        return value

    codes = pd.Series(pd.factorize(_map_unique(series, clean))[0], index=series.index)
    return codes.where(codes >= 0)


def to_labels(series: pd.Series) -> pd.Series:
    """Return readable text for every value; blanks become '(missing)'."""

    def label(value: Any) -> str:
        if pd.isna(value) or not str(value).strip():
            return MISSING_LABEL
        # 2024.0 is only stored that way because the column has gaps.
        if isinstance(value, float) and value.is_integer():
            return str(int(value))
        return str(value).strip()

    return _map_unique(series, label)


def _map_unique(series: pd.Series, change: Callable[[Any], Any]) -> pd.Series:
    """Apply a function once per distinct value; columns repeat values a lot."""
    codes, unique_values = pd.factorize(series, use_na_sentinel=False)
    changed = np.empty(len(unique_values), dtype=object)
    changed[:] = [change(value) for value in unique_values]
    return pd.Series(changed[codes], index=series.index, dtype=object)


# --------------------------------------------------------------------------
# Filters
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Filters:
    """The rows the user wants to see.

    Values within one column mean "any of these"; different columns must all
    match. An empty selection means everything.
    """

    start: date | None = None
    end: date | None = None  # The whole end day is included.
    values: Mapping[str, tuple[str, ...]] = field(default_factory=dict)


def get_filter_mask(
    df: pd.DataFrame, filters: Filters, date_column: str | None = None
) -> pd.Series:
    """Return True for every row that matches all filters.

    Rows without a date never match a date range.
    """
    mask = pd.Series(True, index=df.index)
    if date_column and filters.start:
        mask &= df[date_column] >= pd.Timestamp(filters.start)
    if date_column and filters.end:
        mask &= df[date_column] < pd.Timestamp(filters.end + timedelta(days=1))
    for column, chosen in filters.values.items():
        if chosen:
            mask &= to_labels(df[column]).isin(chosen)
    return mask


def apply_filters(
    df: pd.DataFrame, filters: Filters, date_column: str | None = None
) -> pd.DataFrame:
    """Return a copy with only the rows that match all filters."""
    return df[get_filter_mask(df, filters, date_column)].copy()


def get_filter_options(series: pd.Series) -> list[str]:
    """Return the distinct labels of a column, with '(missing)' last."""
    labels = set(to_labels(series).unique())
    return sorted(labels - {MISSING_LABEL}) + sorted(labels & {MISSING_LABEL})


# --------------------------------------------------------------------------
# KPI formulas
# --------------------------------------------------------------------------


def calculate_by_group(
    data: pd.DataFrame,
    kpi: KpiKey,
    groups: pd.Series,
    aggregation: Aggregation = "sum",
) -> pd.Series:
    """Calculate one KPI for every group. This is the only place with formulas.

    - revenue: sum of the amounts in the selected currency. Returns reduce it.
    - orders: distinct order IDs, without orders that have a negative total.
    - average_order_value: revenue of rows with an order ID / orders that have an
      amount in the selected currency. Orders without one would pull it down.
    - customers: distinct customer IDs; blanks are ignored.
    - units_sold: sum of the quantities. Returns reduce it.
    - metric: the chosen aggregation of the chosen column.
    - gross_revenue: sum of the positive amounts, so revenue before returns.
    - returns_value: sum of the negative amounts (zero or below). Together with
      gross_revenue it adds up to revenue.
    - cost: sum of the line costs, or of quantity x unit cost.
    - gross_profit: revenue - cost, only over rows that have both.
    - gross_margin: gross_profit / revenue of those same rows; missing when that
      revenue is zero or negative.
    - budget: sum of the budget column.

    A result is missing (NaN) when it cannot be calculated, for example because
    every amount is blank or there are no orders to divide by.
    """
    if kpi == "revenue":
        return _sum_by_group(data["amount"], groups, data["amount_is_unknown"])
    if kpi == "units_sold":
        return _sum_by_group(data["quantity"], groups, data["quantity"].isna())
    if kpi == "orders":
        counted = data["order"].where(data["counts_as_order"])
        return counted.groupby(groups).nunique().astype("float64")
    if kpi == "customers":
        return data["customer"].groupby(groups).nunique().astype("float64")
    if kpi == "average_order_value":
        has_both = data["order"].notna() & data["amount"].notna()
        revenue = data["amount"].where(has_both).groupby(groups).sum(min_count=1)
        counted = data["order"].where(has_both & data["counts_as_order"])
        orders = counted.groupby(groups).nunique()
        return revenue / orders.where(orders > 0)
    if kpi == "gross_revenue":
        amounts = data["amount"].clip(lower=0)
        return _sum_by_group(amounts, groups, data["amount_is_unknown"])
    if kpi == "returns_value":
        amounts = data["amount"].clip(upper=0)
        return _sum_by_group(amounts, groups, data["amount_is_unknown"])
    if kpi in ("cost", "budget"):
        return _sum_by_group(data[kpi], groups, data[kpi].isna())
    if kpi in ("gross_profit", "gross_margin"):
        profit = (data["amount"] - data["cost"]).groupby(groups).sum(min_count=1)
        if kpi == "gross_profit":
            return profit
        revenue = data["amount"].where(data["cost"].notna()).groupby(groups).sum()
        return profit / revenue.where(revenue > 0)
    if aggregation == "sum":
        return _sum_by_group(data["metric"], groups, data["metric"].isna())
    return data["metric"].groupby(groups).agg(aggregation).astype("float64")


def _sum_by_group(
    values: pd.Series, groups: pd.Series, is_unknown: pd.Series
) -> pd.Series:
    """Add up values. A group without any value is 0 only if nothing is unknown.

    Example: a day with only USD sales has AED revenue of 0, but a day where the
    amounts are blank has unknown revenue.
    """
    sums = values.groupby(groups).sum(min_count=1)
    has_unknown = is_unknown.groupby(groups).any()
    return sums.mask(sums.isna() & ~has_unknown, 0.0)


def is_total(kpi: KpiKey, aggregation: Aggregation = "sum") -> bool:
    """Return True when "no rows" means 0. Averages have no value without rows."""
    if kpi == "metric":
        return aggregation in ("sum", "count")
    return kpi not in ("average_order_value", "gross_margin")


def calculate_value(
    data: pd.DataFrame, kpi: KpiKey, aggregation: Aggregation = "sum"
) -> float | None:
    """Calculate one KPI over all rows; None when it cannot be calculated."""
    if data.empty:
        return 0.0 if is_total(kpi, aggregation) else None
    everything = pd.Series(0, index=data.index)
    value = calculate_by_group(data, kpi, everything, aggregation).iloc[0]
    return None if pd.isna(value) else float(value)


def get_missing_requirement(roles: ColumnRoles, kpi: KpiKey) -> str:
    """Say which column a KPI needs, or return '' when it can be calculated."""
    needs_revenue = "a revenue column, or both a quantity and a unit price column"
    has_revenue = bool(get_currencies(roles))
    if kpi in ("revenue", "gross_revenue", "returns_value") and not has_revenue:
        return f"Needs {needs_revenue}."
    if kpi == "orders" and not roles.order:
        return "Needs an order ID column."
    if kpi == "average_order_value" and not (has_revenue and roles.order):
        missing = [] if roles.order else ["an order ID column"]
        missing += [] if has_revenue else [needs_revenue]
        return f"Needs {', and '.join(missing)}."
    if kpi == "customers" and not roles.customer:
        return "Needs a customer column."
    if kpi == "units_sold" and not roles.quantity:
        return "Needs a quantity column."
    if kpi == "budget" and not roles.budget:
        return "Needs a budget column."
    has_cost = bool(roles.cost or (roles.quantity and roles.unit_cost))
    if kpi in ("cost", "gross_profit", "gross_margin"):
        missing = []
        if not has_cost:
            missing.append("a total cost column, or both a quantity and a unit cost column")
        if kpi != "cost" and not has_revenue:
            missing.append(needs_revenue)
        return f"Needs {', and '.join(missing)}." if missing else ""
    return ""


def calculate_kpis(
    data: pd.DataFrame, roles: ColumnRoles, currency: str | None = None
) -> dict[KpiKey, Kpi]:
    """Calculate all business KPIs, or explain why one is not available.

    Args:
        data: The selected rows of the result of prepare_data().
    """
    unit = f"{currency} " if currency else ""
    sources = {
        "revenue": get_revenue_source(roles, currency),
        "orders": roles.order,
        "average_order_value": f"Revenue ÷ orders with {unit}amounts",
        "customers": roles.customer,
        "units_sold": roles.quantity,
    }
    empty_reasons = {
        "revenue": f"The selected rows have no {unit}amounts.",
        "average_order_value": f"The selected rows have no orders with {unit}amounts.",
        "units_sold": "The selected rows have no quantities.",
    }
    results: dict[KpiKey, Kpi] = {}
    for key in BUSINESS_KPIS:
        reason = get_missing_requirement(roles, key)
        value = None if reason else calculate_value(data, key)
        if value is None and not reason:
            reason = empty_reasons[key]
        results[key] = Kpi(key, value, sources[key] or "", reason)
    return results


def calculate_breakdown(
    data: pd.DataFrame,
    kpi: KpiKey,
    categories: pd.Series,
    aggregation: Aggregation = "sum",
) -> pd.DataFrame:
    """Calculate a KPI per category, largest first; blanks form '(missing)'."""
    labels = to_labels(categories.loc[data.index])
    values = calculate_by_group(data, kpi, labels, aggregation).dropna()
    table = values.rename("value").rename_axis("category").reset_index()
    return table.sort_values(
        ["value", "category"], ascending=[False, True], ignore_index=True
    )


# --------------------------------------------------------------------------
# Periods and comparison
# --------------------------------------------------------------------------

Preset = Literal["all", "last_30_days", "last_month", "last_12_months", "last_year"]
ComparisonMode = Literal["previous", "last_year"]
Grain = Literal["day", "week", "month", "quarter", "year"]
GRAIN_CODES: dict[Grain, str] = {
    "day": "D", "week": "W", "month": "M", "quarter": "Q", "year": "Y",
}  # fmt: skip


@dataclass(frozen=True)
class Change:
    """The difference from an earlier period."""

    absolute: float
    percent: float | None  # None when the earlier value was zero or negative.


def get_date_span(dates: pd.Series) -> tuple[date, date] | None:
    """Return the first and last date, or None when there are no dates."""
    first, last = dates.min(), dates.max()
    return None if pd.isna(first) else (first.date(), last.date())


def get_preset_range(
    preset: Preset, first: date, last: date
) -> tuple[date, date] | None:
    """Return the dates of a preset, or None for 'all' or an unavailable period.

    Presets count back from the newest date in the data, not from today.
    """
    if preset == "all":
        return None
    if preset == "last_30_days":
        return last - timedelta(days=29), last
    if preset == "last_12_months":
        end_month = pd.Period(last, freq="M")
        if end_month.end_time.date() > last:
            end_month -= 1
        start = (end_month - 11).start_time.date()
        return (start, end_month.end_time.date()) if start >= first else None
    grain: Grain = "month" if preset == "last_month" else "year"
    period = pd.Period(last, freq=GRAIN_CODES[grain])
    if period.end_time.date() > last:
        period -= 1
    start, end = period.start_time.date(), period.end_time.date()
    return (start, end) if end >= first else None


def get_previous_period(
    start: date, end: date, mode: ComparisonMode = "previous"
) -> tuple[date, date]:
    """Return the dates to compare with.

    - previous: whole months are compared with the same number of whole months
      before; any other range with the same number of days just before it.
    - last_year: the same dates one year earlier.
    """
    is_whole_months = start.day == 1 and (end + timedelta(days=1)).day == 1
    if mode == "previous" and not is_whole_months:
        days = (end - start).days + 1
        return start - timedelta(days=days), start - timedelta(days=1)

    months = 12
    if mode == "previous":
        months = 12 * (end.year - start.year) + end.month - start.month + 1
    offset = pd.DateOffset(months=months)
    earlier_start = (pd.Timestamp(start) - offset).date()
    if is_whole_months:
        # Move the day after the end, so that months of any length stay whole.
        after_end = pd.Timestamp(end + timedelta(days=1)) - offset
        return earlier_start, after_end.date() - timedelta(days=1)
    return earlier_start, (pd.Timestamp(end) - offset).date()


def compare(current: float | None, previous: float | None) -> Change | None:
    """Return current - previous, also as a percentage of previous.

    None when either value is unknown. There is no percentage when the earlier
    value is zero (division by zero) or negative (the sign would mislead).
    """
    if current is None or previous is None:
        return None
    absolute = current - previous
    return Change(absolute, 100 * absolute / previous if previous > 0 else None)


# --------------------------------------------------------------------------
# Trends
# --------------------------------------------------------------------------


def count_periods(start: date, end: date, grain: Grain) -> int:
    """Return how many days, weeks, months, quarters or years a range touches."""
    if grain == "day":
        return (end - start).days + 1
    if grain == "week":
        return ((end - start).days + start.weekday()) // 7 + 1
    years = end.year - start.year
    if grain == "quarter":
        return 4 * years + (end.month - 1) // 3 - (start.month - 1) // 3 + 1
    return years + 1 if grain == "year" else 12 * years + end.month - start.month + 1


def get_period_starts(dates: pd.Series, grain: Grain) -> pd.Series:
    """Return the first day of the period of each date; blanks stay blank."""
    if grain == "quarter":  # NumPy has no quarters.
        months = dates.dt.month - 1
        starts = get_period_starts(dates, "month").to_numpy().astype("datetime64[M]")
        starts = starts - (months % 3).fillna(0).astype("int64").to_numpy()
    elif grain == "week":  # NumPy weeks start on Thursday; these start on Monday.
        days = dates.to_numpy().astype("datetime64[D]")
        starts = days - dates.dt.day_of_week.fillna(0).astype("int64").to_numpy()
    else:
        starts = dates.to_numpy().astype(f"datetime64[{GRAIN_CODES[grain]}]")
    return pd.Series(starts.astype("datetime64[s]"), index=dates.index)


def calculate_trend(
    data: pd.DataFrame,
    kpi: KpiKey,
    grain: Grain,
    start: date,
    end: date,
    aggregation: Aggregation = "sum",
) -> pd.DataFrame:
    """Calculate a KPI for every period from start to end.

    Periods without rows are 0 for totals and a gap for averages. Rows without a
    date are left out. 'is_complete' is False when the range covers only part of
    a period. An order with rows in two periods counts in both.
    """
    code = GRAIN_CODES[grain]
    periods = pd.period_range(start, end, freq=code)
    dates = data["date"].dt.tz_localize(None)
    values = calculate_by_group(data, kpi, get_period_starts(dates, grain), aggregation)
    has_rows = periods.start_time.isin(values.index)
    values = values.reindex(periods.start_time)
    if is_total(kpi, aggregation):
        values = values.where(has_rows, 0.0)
    return pd.DataFrame(
        {
            "period": periods.start_time,
            "value": values.to_numpy(),
            "is_complete": (periods.start_time >= pd.Timestamp(start))
            & (periods.end_time < pd.Timestamp(end + timedelta(days=1))),
        }
    )


# --------------------------------------------------------------------------
# Data checks that the user should know about
# --------------------------------------------------------------------------


def count_amounts(data: pd.DataFrame) -> AmountCoverage:
    """Count the rows with and without an amount in the selected currency."""
    with_amount = int(data["amount"].notna().sum())
    unknown = int(data["amount_is_unknown"].sum())
    return AmountCoverage(
        rows=len(data),
        with_amount=with_amount,
        only_other_currency=len(data) - with_amount - unknown,
        without_amount=unknown,
    )


def count_returned_orders(data: pd.DataFrame) -> int:
    """Count the orders that are left out because their total is negative."""
    return int(data["order"].where(~data["counts_as_order"]).nunique())


def has_repeated_totals(df: pd.DataFrame, roles: ColumnRoles) -> bool:
    """Return True when order totals seem to be repeated on every order line.

    Adding such a column up counts each order several times. The pattern is: at
    least three orders have several lines, and in 80% of them all lines show the
    same amount.
    """
    if not (roles.order and roles.amount):
        return False
    orders = _to_codes(df[roles.order], ())
    for column in roles.amount:
        lines = _to_numbers(df[column]).groupby(orders).agg(["count", "min", "max"])
        lines = lines[(lines["count"] >= 2) & (lines["max"] != 0)]
        if len(lines) >= 3 and (lines["min"] == lines["max"]).mean() >= 0.8:
            return True
    return False
