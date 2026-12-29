"""Pieces shared by the pages: column choice, trend, breakdown and formatting.

This file only handles the user interface. Formulas live in src/kpis.py and the
rules for finding columns live in src/column_roles.py.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date
from typing import Any

import pandas as pd
import plotly.express as px
import streamlit as st

from dashboard.chart_style import (
    CHART_COLOR,
    PERCENT_FORMAT,
    get_label_formats,
    style_chart,
)
from src import column_roles, kpis
from src.column_roles import ColumnRoles, Role
from src.kpis import KpiKey

MAX_CATEGORIES_SHOWN = 10
MAX_TREND_POINTS = 5_000
NO_CHANGE = "No change"

ROLE_LABELS: dict[Role, str] = {
    "date": "Date",
    "amount": "Revenue",
    "quantity": "Quantity",
    "unit_price": "Unit price",
    "order": "Order ID",
    "customer": "Customer",
    "category": "Category",
    "country": "Country or market",
    "product": "Product",
    "cost": "Total cost",
    "unit_cost": "Unit cost",
    "budget": "Budget",
}
KPI_LABELS: dict[KpiKey, str] = {
    "revenue": "Revenue",
    "orders": "Orders",
    "average_order_value": "Average order value",
    "customers": "Customers",
    "units_sold": "Units sold",
}
GRAIN_LABELS = {
    "day": "Daily",
    "week": "Weekly",
    "month": "Monthly",
    "quarter": "Quarterly",
    "year": "Yearly",
}


@dataclass(frozen=True)
class Display:
    """How to name and format the values of one KPI."""

    label: str
    currency: str | None = None
    decimals: int = 0
    is_percentage: bool = False


@dataclass(frozen=True)
class Period:
    """The chosen dates and what the data covers."""

    first: date
    last: date
    chosen: tuple[date, date] | None = None  # None means all data.
    comparison: str = "none"


# --------------------------------------------------------------------------
# Settings that survive a re-run
# --------------------------------------------------------------------------


def reset_when_data_changed(data_version: tuple) -> None:
    """Forget the filters after a change of the data; say so if any were active."""
    state = st.session_state
    old_version = state.get("kpi_data_version")
    if old_version == data_version:
        return
    if old_version is None or old_version[0] != data_version[0]:
        state["kpi_role_choices"] = {}  # Another file has other columns.
    if state.get("kpi_has_filters"):
        st.info("The data has changed, so the filters were reset.")
    state["kpi_data_version"] = data_version
    state.pop("page_results", None)  # See selection.remember().
    state["column_facts"] = {}
    reset_filters()


def remember_columns(name: object, find: Callable[[], Any]) -> Any:
    """Return something about the columns of the dataset, found once until the data changes.

    Looking through all values takes over a second for large files, and the toolbar needs
    it after every click. Do not modify the result.
    """
    facts = st.session_state["column_facts"]
    if name not in facts:
        facts[name] = find()
    return facts[name]


def reset_filters() -> None:
    # New keys give every widget its starting value again.
    st.session_state["kpi_round"] = st.session_state.get("kpi_round", 0) + 1
    st.session_state["kpi_has_filters"] = False


def make_key(name: str) -> str:
    return f"kpi-{st.session_state['kpi_round']}-{name}"


def choose_roles(
    df: pd.DataFrame, percentages: list[str]
) -> tuple[ColumnRoles, list[str]]:
    """Show the detected columns and let the user correct them.

    Also returns notes about columns that need the user's attention.
    """
    suggestions = remember_columns(
        "suggestions", lambda: column_roles.suggest_roles(df, ignored=percentages)
    )
    choices = st.session_state["kpi_role_choices"]
    notes = []
    chosen = {}
    st.caption("The app found these columns by name and type. Change any that are wrong.")
    grid = st.columns(2)
    for position, (role, suggestion) in enumerate(suggestions.items()):
        found = remember_columns(
            ("options", role), lambda role=role: column_roles.get_role_options(df, role)
        )
        options = [(), *found]
        if suggestion.columns not in options:
            options.append(suggestion.columns)
        # The user's own choice is kept while its column still exists.
        default = choices.get(role, suggestion.columns)
        if default not in options:
            default = suggestion.columns
        chosen[role] = grid[position % 2].selectbox(
            ROLE_LABELS[role],
            options,
            index=options.index(default),
            format_func=lambda columns: " / ".join(columns) or "Not used",
            key=f"kpi-role-{st.session_state['kpi_data_version']}-{role}",
            persist_state="session",
        )
        if chosen[role] != suggestion.columns:
            choices[role] = chosen[role]
        else:
            choices.pop(role, None)
        if suggestion.note and not chosen[role]:
            notes.append(f"**{ROLE_LABELS[role]}:** {escape(suggestion.note)}")
    return column_roles.build_roles(chosen), notes


def choose_currency(df: pd.DataFrame, roles: ColumnRoles) -> str | None:
    """Let the user pick one currency when the data has several."""
    currencies = kpis.get_currencies(roles)
    if len(currencies) < 2:
        return currencies[0] if currencies else None
    columns = roles.amount or roles.unit_price
    # Start with the currency that has the most amounts.
    counts = [int(df[column].notna().sum()) for column in columns]
    return st.radio(
        "Currency",
        currencies,
        index=counts.index(max(counts)),
        horizontal=True,
        help="Currencies are never added together or converted. Orders, customers "
        "and units sold do not depend on this choice.",
        key=make_key("currency"),
        persist_state="session",
    )


# --------------------------------------------------------------------------
# Charts
# --------------------------------------------------------------------------


# --------------------------------------------------------------------------
# Charts
# --------------------------------------------------------------------------


def get_earlier(
    df: pd.DataFrame,
    data: pd.DataFrame,
    roles: ColumnRoles,
    period: Period | None,
    values: dict[str, tuple[str, ...]],
) -> tuple[pd.DataFrame | None, tuple[date, date] | None]:
    """Return the rows and dates to compare with, or say why there are none."""
    if not (period and period.chosen and period.comparison != "none"):
        return None, None
    dates = kpis.get_previous_period(*period.chosen, period.comparison)
    if dates[0] < period.first:
        st.caption(
            f"No comparison: it needs data from {format_date(dates[0])}, "
            f"but the data starts on {format_date(period.first)}."
        )
        return None, None
    mask = kpis.get_filter_mask(df, kpis.Filters(*dates, values), roles.date)
    return data[mask], dates


def show_trend(
    selected: pd.DataFrame,
    kpi: KpiKey,
    grain: kpis.Grain,
    start: date,
    end: date,
    display: Display,
    aggregation: str,
    key: str = "kpi-trend-chart",
    on_select: Callable[[], None] | None = None,
) -> None:
    points = kpis.count_periods(start, end, grain)
    if points > MAX_TREND_POINTS:
        st.info(f"{points:,} points are too many to show. Choose a longer step.")
        return
    trend = kpis.calculate_trend(selected, kpi, grain, start, end, aggregation)
    st.write(f"**{escape(display.label)}: {GRAIN_LABELS[grain].lower()} trend**")
    chart = px.line(
        trend,
        x="period",
        y="value",
        labels={"period": "", "value": axis_title(display)},
        color_discrete_sequence=[CHART_COLOR],
    )
    # Hollow points mark incomplete periods; long series only mark those.
    show_all = points <= 62
    chart.update_traces(
        mode="lines+markers",
        line_width=2,
        marker={
            "size": [8 if show_all or not done else 0 for done in trend["is_complete"]],
            "symbol": [
                "circle" if done else "circle-open" for done in trend["is_complete"]
            ],
        },
        hovertemplate=f"%{{x}}<br>%{{y:{value_format(display)}}}<extra></extra>",
    )
    chart.update_xaxes(
        hoverformat={
            "day": "%d %b %Y", "week": "%d %b %Y", "month": "%b %Y", "quarter": "Q%q %Y", "year": "%Y"
        }[grain]
    )
    if points <= 12:  # Few points: one label each, without invented dates between.
        chart.update_xaxes(
            tickvals=trend["period"],
            tickformat={
                "day": "%d %b", "week": "%d %b", "month": "%b %Y", "quarter": "Q%q %Y", "year": "%Y"
            }[grain],
        )
    chart.update_yaxes(tickformat=axis_format(display), rangemode="tozero")
    st.plotly_chart(style_chart(chart, 340), width="stretch", key=key,
                    alt=f"{GRAIN_LABELS[grain]} trend of {display.label}", **make_clickable(on_select))  # fmt: skip

    notes = []
    if on_select:
        notes.append("Click a point to look at that period only.")
    if not trend["is_complete"].all():
        notes.append(
            f"Hollow points are incomplete periods: the figures cover "
            f"{format_range(start, end)}."
        )
    if trend["value"].isna().any():
        notes.append("Gaps are periods without a value to show.")
    if kpi in ("orders", "customers", "average_order_value"):
        notes.append(
            "An order or customer active in several periods counts in each of them."
        )
    if notes:
        st.caption(" ".join(notes))


def show_breakdown(
    selected: pd.DataFrame,
    kpi: KpiKey,
    categories: pd.Series,
    display: Display,
    aggregation: str,
    key: str = "kpi-breakdown-chart",
    on_select: Callable[[], None] | None = None,
) -> None:
    table = kpis.calculate_breakdown(selected, kpi, categories, aggregation)
    if table.empty:
        return
    top = table.head(MAX_CATEGORIES_SHOWN)
    st.write(f"**{escape(display.label)} by {escape(str(categories.name))}**")
    notes = []
    if len(table) > len(top):
        notes.append(f"Showing the top {len(top)} of {len(table):,}.")
    if kpi in ("orders", "customers"):
        notes.append(
            "An order or customer found in several groups counts in each of them, so "
            "the bars can add up to more than the total."
        )
    if notes:
        st.caption(" ".join(notes))
    chart = px.bar(
        top,
        x="value",
        y="category",
        orientation="h",
        labels={"value": axis_title(display), "category": str(categories.name)},
        color_discrete_sequence=[CHART_COLOR],
    )
    chart.update_traces(
        texttemplate=get_label_formats(top["value"], display.is_percentage),
        hovertemplate=f"%{{y}}<br>%{{x:{value_format(display)}}}<extra></extra>",
    )
    chart.update_xaxes(tickformat=axis_format(display))
    # "category" keeps labels such as "2024" from being treated as numbers.
    chart.update_yaxes(type="category", autorange="reversed")
    st.plotly_chart(style_chart(chart, 90 + 32 * max(len(top), 3)), width="stretch", key=key,
                    alt=f"{display.label} by {categories.name}", **make_clickable(on_select))  # fmt: skip
    if on_select:
        st.caption("Click a bar to filter the page, and again to undo it.")


def make_clickable(on_select: Callable[[], None] | None) -> dict:
    """Return the options of a chart that reacts to a click."""
    return {"on_select": on_select, "selection_mode": "points"} if on_select else {}


# --------------------------------------------------------------------------
# Formatting
# --------------------------------------------------------------------------


def format_value(value: float, display: Display) -> str:
    """Format a value, such as 'AED 1,234.50' or '12.5%'."""
    if display.is_percentage:
        # Adding zero turns -0.0 into 0.0.
        return f"{round(100 * value, 2) + 0.0:,.2f}%"
    text = f"{abs(value):,.{display.decimals}f}"
    # Avoid "-0.00" for tiny rounding errors.
    sign = "-" if value < 0 and float(text.replace(",", "")) else ""
    unit = f"{display.currency} " if display.currency else ""
    return f"{sign}{unit}{text}"


def shorten_value(value: float, display: Display) -> str:
    """Shorten large values so that they fit on a card."""
    if display.is_percentage or abs(value) < 100_000:
        return format_value(value, display)
    if abs(value) < 100_000_000:
        return format_value(value, replace(display, decimals=0))
    return format_value(value / 1_000_000, replace(display, decimals=2)) + "M"


def format_change(change: kpis.Change, display: Display) -> str:
    """Format a change, such as '+AED 50.00 (+12.5%)'."""
    if change.absolute == 0:
        return NO_CHANGE
    if display.is_percentage:
        text = f"{100 * change.absolute:+,.2f} points"
    else:
        text = format_value(change.absolute, display)
        text = text if text.startswith("-") else f"+{text}"
    if change.percent is not None:
        text += f" ({change.percent:+,.1f}%)"
    return text


def format_date(day: date) -> str:
    return f"{day.day} {day:%b %Y}"


def format_range(start: date, end: date) -> str:
    return f"{format_date(start)} to {format_date(end)}"


def count(number: int, noun: str) -> str:
    return f"{number:,} {noun}" + ("" if number == 1 else "s")


def axis_title(display: Display) -> str:
    return f"{display.label} ({display.currency})" if display.currency else display.label


def axis_format(display: Display) -> str | None:
    # Plotly's own format handles both 2M and 0.3; the "s" format shows 0.3 as 300m.
    return PERCENT_FORMAT if display.is_percentage else None


def value_format(display: Display) -> str:
    return PERCENT_FORMAT if display.is_percentage else f",.{display.decimals}f"


def escape(text: str) -> str:
    """Stop Markdown in column names from being interpreted."""
    return re.sub(r"([\\`*_{}\[\]<>#$~|:])", r"\\\1", text)