"""The KPI card: value, change, small trend chart and an explanation on hover."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

import pandas as pd
import streamlit as st

from dashboard import kpi_view
from dashboard.kpi_view import Display, escape
from dashboard.selection import Selection, fit_on_card
from src import business, column_roles, kpis, periods
from src.report import CALCULATIONS

NO_EARLIER_DATA = "No earlier data"
STEP_NAMES = {"day": "day", "week": "week", "month": "month", "year": "year"}
# More returns are bad; more costs are neither good nor bad on their own.
DELTA_COLORS = {"up": "normal", "down": "inverse", "neutral": "off"}


@dataclass(frozen=True)
class Card:
    """Everything one card shows. The values come from the tested calculations."""

    display: Display
    value: float | None
    before: float | None = None
    formula: str = ""
    calculation: str = ""  # With the figures of this period
    source: str = ""  # Columns
    better: str = "up"  # "up", "down" or "neutral"
    series: tuple[float, ...] = ()
    step: str = ""
    reason: str = ""  # Why there is no value


def make_card(
    selection: Selection, kpi: kpis.KpiKey, display: Display, better: str = "up"
) -> Card:
    """Build the card of one KPI."""
    roles, rows = selection.roles, selection.selected
    value = business.calculate(rows, roles, kpi)
    if value is None:
        reason = kpis.get_missing_requirement(roles, kpi) or "The selected rows have no values."
        return Card(display, None, reason=reason)
    before = None
    if selection.earlier is not None:
        before = business.calculate(selection.earlier, roles, kpi)
    series, step = [], ""
    if selection.dates:
        series, step = periods.calculate_series(rows, kpi, *selection.dates)
    unit = selection.currency or ""
    return Card(
        display, value, before, CALCULATIONS[kpi], periods.explain_value(rows, kpi, unit),
        get_columns(selection, kpi), better, tuple(series), step,
    )  # fmt: skip


def make_custom_card(
    selection: Selection, display: Display, calculate: Callable[[pd.DataFrame], float | None],
    formula: str, better: str = "up", source: str = "",
    reason: str = "The selected rows have no values.",
) -> Card:
    """Build a card for a figure that is not one of the KPI keys, such as a share."""
    value = calculate(selection.selected)
    if value is None:
        return Card(display, None, reason=reason)
    before = None if selection.earlier is None else calculate(selection.earlier)
    series, step = [], ""
    if selection.dates:
        series, step = periods.calculate_custom_series(
            selection.selected, calculate, *selection.dates
        )
    return Card(
        display, value, before, formula, source=source or get_columns(selection, "revenue"),
        better=better, series=tuple(series), step=step,
    )  # fmt: skip


def get_columns(selection: Selection, kpi: kpis.KpiKey) -> str:
    """Name the columns that a KPI uses."""
    roles = selection.roles
    revenue = kpis.get_revenue_source(roles, selection.currency) if "amount" in selection.data else ""
    cost = next(
        (c for c in roles.cost or roles.unit_cost
         if column_roles.get_currency(c) == selection.currency), ""
    )  # fmt: skip
    if cost and not roles.cost:
        cost = f"{roles.quantity} × {cost}"
    parts = {
        "orders": [roles.order], "customers": [roles.customer], "units_sold": [roles.quantity],
        "average_order_value": [revenue, roles.order], "cost": [cost],
        "gross_profit": [revenue, cost], "gross_margin": [revenue, cost],
    }.get(kpi, [revenue])  # fmt: skip
    return ", ".join(part for part in parts if part)


def show_cards(selection: Selection, cards: list[Card], key: str) -> None:
    """Show the cards in one row; on narrow screens they wrap (see style.css)."""
    with st.container(key=f"cards_{key}"):
        for place, card in zip(st.columns(len(cards)), cards):
            with place:
                show_card(selection, card)


def show_card(selection: Selection, card: Card) -> None:
    name = escape(card.display.label)
    if card.value is None:
        st.metric(name, "Not available", help=escape(card.reason), border=True,
                  height="stretch", delta_description="Hover over the icon to see why")  # fmt: skip
        return
    change = kpis.compare(card.value, card.before)
    delta, note = None, None
    if change is not None:
        delta, note = format_delta(change, card.display), get_comparison_name(selection)
    elif selection.earlier is not None:
        note = "No earlier value"
    elif selection.wants_comparison:
        note = NO_EARLIER_DATA
    is_flat = delta == kpi_view.NO_CHANGE
    st.metric(
        name, fit_on_card(card.value, card.display),
        # An empty change keeps all cards at the same height.
        delta=delta, delta_description=note,
        delta_color="off" if is_flat else DELTA_COLORS[card.better],
        delta_arrow="off" if is_flat or delta is None else "auto",
        chart_data=list(card.series) or None, chart_type="area",
        help=describe_card(selection, card, change), border=True, height="stretch",
    )  # fmt: skip


def format_delta(change: kpis.Change, display: Display) -> str:
    """Return the change in percent, in points for shares, or else the difference."""
    if change.absolute == 0:
        return kpi_view.NO_CHANGE
    if display.is_percentage:
        return f"{100 * change.absolute:+,.1f} points"
    if change.percent is not None:
        return f"{change.percent:+,.1f}%"
    text = kpi_view.format_value(change.absolute, display)
    return text if text.startswith("-") else f"+{text}"


def get_comparison_name(selection: Selection) -> str:
    """Return the label next to a change, such as 'vs last year'."""
    if selection.earlier_dates is None or not selection.period or not selection.period.chosen:
        return ""
    last_year = kpis.get_previous_period(*selection.period.chosen, "last_year")
    return "vs last year" if selection.earlier_dates == last_year else "vs previous period"


def format_exact(value: float) -> str:
    """Return the value without separators or rounding for display."""
    return f"{value:.6f}".rstrip("0").rstrip(".")


def format_dates(dates: tuple[date, date] | None) -> str:
    return kpi_view.format_range(*dates) if dates else "All rows (no dates)"


def describe_card(selection: Selection, card: Card, change: kpis.Change | None) -> str:
    """Return the text behind the info icon, as Markdown."""
    show = lambda value: escape(kpi_view.format_value(value, card.display))  # noqa: E731
    rows = [
        ("Exact value", format_exact(card.value)),
        ("Shown as", show(card.value)),
        ("Period", format_dates(selection.dates)),
        ("Formula", card.formula),
        ("This period", card.calculation),
    ]
    if change is not None:
        rows += [
            ("Earlier value", show(card.before)),
            ("Change", escape(kpi_view.format_change(change, card.display))),
            ("Compared with", format_dates(selection.earlier_dates)),
            ("Method", "Share now - share earlier, in percentage points"
             if card.display.is_percentage else "(This period - earlier) ÷ earlier"),
        ]  # fmt: skip
    elif selection.earlier is not None:
        rows.append(("Comparison", "The earlier period has no value."))
    elif selection.wants_comparison:
        rows.append(("Comparison", "The data does not cover the whole earlier period."))
    if card.series:
        rows.append(("Small chart", f"One point per full {STEP_NAMES[card.step]}"))
    rows.append(("Source", ", ".join(
        escape(part) for part in (card.source, selection.source.name) if part
    )))  # fmt: skip
    lines = "\n".join(f"| {name} | {text} |" for name, text in rows if text)
    return f"**{escape(card.display.label)}**\n\n| | |\n|---|---|\n{lines}"
