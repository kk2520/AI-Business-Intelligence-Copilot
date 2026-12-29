"""Steps for small trend charts, the starting period, and explanations of KPI values.

All formulas stay in kpis.py. This module only applies them to parts of the data or
says with which figures they were calculated.
"""

from collections.abc import Callable
from datetime import date

import pandas as pd

from src import kpis
from src.kpis import KpiKey

MIN_POINTS = 3  # Fewer points do not show a trend.


def choose_step(start: date, end: date) -> kpis.Grain:
    """Return the most readable step for a range of dates."""
    days = (end - start).days + 1
    if days <= 62:
        return "day"
    if days <= 180:
        return "week"
    return "month" if days <= 5 * 366 else "year"


def get_default_period(first: date, last: date) -> tuple[date, date] | None:
    """Return the last 12 full months if the data also covers the 12 months before."""
    period = kpis.get_preset_range("last_12_months", first, last)
    if period is None or kpis.get_previous_period(*period, "last_year")[0] < first:
        return None
    return period


def calculate_series(
    data: pd.DataFrame, kpi: KpiKey, start: date, end: date
) -> tuple[list[float], kpis.Grain]:
    """Return a KPI for every complete period, for the small chart on a card.

    Incomplete periods are left out, because part of a month would look like a drop.
    The list is empty when there are too few points.
    """
    step = choose_step(start, end)
    trend = kpis.calculate_trend(data, kpi, step, start, end)
    values = trend.loc[trend["is_complete"], "value"].dropna().tolist()
    return (values if len(values) >= MIN_POINTS else []), step


def calculate_custom_series(
    data: pd.DataFrame, calculate: Callable[[pd.DataFrame], float | None],
    start: date, end: date,
) -> tuple[list[float], kpis.Grain]:
    """Like calculate_series(), for figures that are not one of the KPI keys."""
    step = choose_step(start, end)
    dates = data["date"].dt.tz_localize(None)
    parts = dict(list(data.groupby(kpis.get_period_starts(dates, step))))
    values = []
    for period in pd.period_range(start, end, freq=kpis.GRAIN_CODES[step]):
        is_complete = period.start_time.date() >= start and period.end_time.date() <= end
        rows = parts.get(period.start_time)
        value = calculate(rows) if is_complete and rows is not None else None
        if value is not None:
            values.append(float(value))
    return (values if len(values) >= MIN_POINTS else []), step


def explain_value(data: pd.DataFrame, kpi: KpiKey, unit: str = "") -> str:
    """Say with which figures a KPI was calculated, such as '900.00 ÷ 3 orders'.

    Args:
        data: The rows the KPI was calculated from.
        unit: The currency.
    """
    def total(rows: pd.DataFrame, key: KpiKey) -> str:
        value = kpis.calculate_value(rows, key)
        return "no value" if value is None else f"{unit} {value:,.2f}".strip()

    if kpi in ("revenue", "gross_revenue", "returns_value"):
        amounts = data["amount"].dropna()
        kind = ""
        if kpi != "revenue":
            is_positive = kpi == "gross_revenue"
            amounts = amounts[amounts > 0] if is_positive else amounts[amounts < 0]
            kind = "positive " if is_positive else "negative "
        return f"Sum of {len(amounts):,} {kind}amounts"
    if kpi == "orders":
        returned = kpis.count_returned_orders(data)
        return f"{data['order'].nunique():,} different order IDs - {returned:,} returns"
    if kpi == "customers":
        return f"{data['customer'].nunique():,} different IDs in {len(data):,} rows"
    if kpi == "units_sold":
        return f"Sum of {int(data['quantity'].notna().sum()):,} quantities"
    if kpi in ("cost", "budget"):
        return f"Sum of {int(data[kpi].notna().sum()):,} values"
    if kpi == "average_order_value":
        both = data[data["order"].notna() & data["amount"].notna()]
        orders = kpis.calculate_value(both, "orders") or 0
        return f"{total(both, 'revenue')} ÷ {orders:,.0f} orders"
    if kpi in ("gross_profit", "gross_margin"):
        both = data[data["amount"].notna() & data["cost"].notna()]
        revenue = total(both, "revenue")
        if kpi == "gross_profit":
            return f"{revenue} - {total(both, 'cost')}"
        return f"{total(both, 'gross_profit')} ÷ {revenue}"
    return ""
