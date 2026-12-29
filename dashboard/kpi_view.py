"""The Dashboard tab: columns used, filters, KPI cards, trend and breakdown.

This file only handles the user interface. Formulas live in src/kpis.py and the
rules for finding columns live in src/column_roles.py.
"""

import calendar
import re
from dataclasses import dataclass, replace
from datetime import date

import pandas as pd
import plotly.express as px
import streamlit as st

from dashboard.chart_style import (
    CHART_COLOR,
    PERCENT_FORMAT,
    get_label_formats,
)
from src import analytics, column_roles, kpis
from src.column_roles import ColumnRoles, Role
from src.kpis import KpiKey

CARDS_PER_ROW = 3
MAX_CATEGORIES_SHOWN = 10
MAX_FILTER_VALUES = 10_000  # Longer lists would make the browser slow.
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
AGGREGATION_LABELS = {
    "mean": "Average",
    "sum": "Sum",
    "median": "Median",
    "count": "Count of values",
}
PRESET_LABELS = {
    "all": "All data",
    "last_30_days": "Last 30 days",
    "last_month": "Last full month",
    "last_year": "Last full year",
    "custom": "Custom dates",
}
COMPARISON_LABELS = {
    "previous": "Previous period",
    "last_year": "Same period last year",
    "none": "No comparison",
}
GRAIN_LABELS = {
    "day": "Daily",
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


# A fragment re-runs alone, so using a filter does not recalculate other tabs.
@st.fragment
def show_dashboard(
    df: pd.DataFrame,
    percentages: list[str],
    data_version: tuple,
    cleaning_report: list[str],
) -> None:
    """Show the Dashboard tab.

    Args:
        percentages: Columns that hold fractions and are shown as percentages.
        data_version: Changes with every new file, conversion or cleaning. The
            first item identifies the file.
        cleaning_report: The changes made by cleaning, or an empty list.
    """
    if df.empty:
        st.warning("There are no rows left. Go back to the original data.")
        return
    reset_when_data_changed(data_version)

    roles = choose_roles(df, percentages)
    is_filled = any("with Unknown" in change for change in cleaning_report)
    ignored_ids = ("Unknown",) if is_filled else ()

    st.subheader("Filters")
    currency = choose_currency(df, roles)
    period = choose_period(df, roles)
    if period == "incomplete":
        st.info("Choose an end date to continue.")
        return
    selected_values = choose_values(df, roles)
    st.button("Reset filters", on_click=reset_filters)

    start, end = period.chosen if period and period.chosen else (None, None)
    st.session_state["kpi_has_filters"] = bool(start or any(selected_values.values()))
    metric, aggregation = choose_metric(df, roles, percentages)

    # The complete data is prepared first. Filters are applied afterwards, so they
    # cannot change which orders count as returns.
    data = kpis.prepare_data(df, roles, currency, metric, ignored_ids)
    filters = kpis.Filters(start, end, selected_values)
    selected = data[kpis.get_filter_mask(df, filters, roles.date)]
    if selected.empty:
        st.warning("No rows match these filters. Change or reset them.")
        return

    earlier, earlier_dates = get_earlier(df, data, roles, period, selected_values)

    displays = get_displays(currency, metric, aggregation, percentages)
    st.subheader("Key figures")
    summary = f"{len(selected):,} of {len(df):,} rows selected."
    if earlier is not None:
        summary += f" Changes are compared with {format_range(*earlier_dates)}."
    st.caption(summary)
    available = show_cards(
        selected, roles, currency, metric, aggregation, displays, earlier
    )
    show_notes(df, data, selected, roles, currency, period, filters, cleaning_report)

    if available:
        show_charts(df, selected, roles, period, available, displays, aggregation)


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
        st.info("The data has changed, so the dashboard filters were reset.")
    state["kpi_data_version"] = data_version
    reset_filters()


def reset_filters() -> None:
    # New keys give every widget its starting value again.
    st.session_state["kpi_round"] = st.session_state.get("kpi_round", 0) + 1
    st.session_state["kpi_has_filters"] = False


def make_key(name: str) -> str:
    return f"kpi-{st.session_state['kpi_round']}-{name}"


def choose_roles(df: pd.DataFrame, percentages: list[str]) -> ColumnRoles:
    """Show the detected columns and let the user correct them."""
    suggestions = column_roles.suggest_roles(df, ignored=percentages)
    choices = st.session_state["kpi_role_choices"]
    notes = []
    chosen = {}
    with st.expander("Columns used"):
        st.caption(
            "The app found these columns by name and type. Change any that are wrong."
        )
        grid = st.columns(3)
        for position, (role, suggestion) in enumerate(suggestions.items()):
            options = [(), *column_roles.get_role_options(df, role)]
            if suggestion.columns not in options:
                options.append(suggestion.columns)
            # The user's own choice is kept while its column still exists.
            default = choices.get(role, suggestion.columns)
            if default not in options:
                default = suggestion.columns
            chosen[role] = grid[position % 3].selectbox(
                ROLE_LABELS[role],
                options,
                index=options.index(default),
                format_func=lambda columns: " / ".join(columns) or "Not used",
                key=f"kpi-role-{st.session_state['kpi_data_version']}-{role}",
                persist_state="page",
            )
            if chosen[role] != suggestion.columns:
                choices[role] = chosen[role]
            else:
                choices.pop(role, None)
            if suggestion.note and not chosen[role]:
                notes.append(f"**{ROLE_LABELS[role]}:** {escape(suggestion.note)}")
    if notes:
        st.info("\n\n".join(notes))
    return column_roles.build_roles(chosen)


def choose_currency(df: pd.DataFrame, roles: ColumnRoles) -> str | None:
    """Let the user pick one currency when the data has several."""
    currencies = kpis.get_currencies(roles)
    if len(currencies) < 2:
        return currencies[0] if currencies else None
    columns = roles.amount or roles.unit_price
    # Start with the currency that has the most amounts.
    counts = [int(df[column].notna().sum()) for column in columns]
    return st.radio(
        "Currency for revenue and average order value",
        currencies,
        index=counts.index(max(counts)),
        horizontal=True,
        help="Currencies are never added together or converted. Orders, customers "
        "and units sold do not depend on this choice.",
        key=make_key("currency"),
        persist_state="page",
    )


def choose_period(df: pd.DataFrame, roles: ColumnRoles) -> Period | str | None:
    """Return the chosen period, None without dates, or 'incomplete'."""
    span = kpis.get_date_span(df[roles.date]) if roles.date else None
    if span is None:
        st.caption("Choose a date column under 'Columns used' to see trends.")
        return None
    first, last = span
    ranges = {
        preset: kpis.get_preset_range(preset, first, last)
        for preset in PRESET_LABELS
        if preset != "custom"
    }
    left, middle, right = st.columns(3)
    preset = left.selectbox(
        "Period",
        [p for p in PRESET_LABELS if p in ("all", "custom") or ranges[p]],
        format_func=PRESET_LABELS.get,
        help=f"The data covers {format_range(first, last)}. Periods count back from "
        "the newest date in the data, not from today.",
        key=make_key("period"),
        persist_state="page",
    )
    if preset == "all":
        return Period(first, last)
    if preset == "custom":
        month_end = calendar.monthrange(last.year, last.month)[1]
        chosen = middle.date_input(
            "Dates",
            value=(first, last),
            # Whole months can be chosen even if nothing happened on the edges.
            min_value=first.replace(day=1),
            max_value=last.replace(day=month_end),
            quick_select_options=False,
            key=make_key("dates"),
            persist_state="page",
        )
        if len(chosen) != 2:  # Only the start has been clicked so far.
            return "incomplete"
    else:
        chosen = ranges[preset]
        middle.text_input("Dates", format_range(*chosen), disabled=True)
    comparison = right.selectbox(
        "Compare with",
        list(COMPARISON_LABELS),
        format_func=COMPARISON_LABELS.get,
        key=make_key("comparison"),
        persist_state="page",
    )
    return Period(first, last, tuple(chosen), comparison)


def choose_values(df: pd.DataFrame, roles: ColumnRoles) -> dict[str, tuple[str, ...]]:
    """Show one list per filter column and return the selected values."""
    main = [c for c in (roles.category, roles.country, roles.product) if c]
    others = [
        column
        for (column,) in column_roles.get_role_options(df, "category")
        if column not in main
    ]
    extra = []
    grid = st.columns(3)  # Created first, so the main filters come first.
    if others:
        extra = st.multiselect(
            "More filters",
            others,
            placeholder="Add a column to filter by",
            key=make_key("more"),
            persist_state="page",
        )
    columns = list(dict.fromkeys(main + extra))
    selected = {}
    for position, column in enumerate(columns):
        options = kpis.get_filter_options(df[column])
        place = grid[position % 3]
        if len(options) > MAX_FILTER_VALUES:
            place.caption(
                f"{escape(column)} has {len(options):,} different values, "
                "which is too many for a filter."
            )
            continue
        selected[column] = tuple(
            place.multiselect(
                escape(column),
                options,
                placeholder="All",
                key=make_key(f"values-{column}"),
                persist_state="page",
            )
        )
    return selected


def choose_metric(
    df: pd.DataFrame, roles: ColumnRoles, percentages: list[str]
) -> tuple[str | None, str]:
    """Let the user add a KPI for any numeric column."""
    columns = analytics.get_numeric_columns(df)
    if not columns:
        return None, "sum"
    default = None
    if all(kpis.get_missing_requirement(roles, key) for key in KPI_LABELS):
        # Without any sales columns, start with a number that is not an ID.
        ids = column_roles.get_id_columns(df)
        default = next((i for i, name in enumerate(columns) if name not in ids), None)
    left, right, _ = st.columns(3)
    metric = left.selectbox(
        "Other metric",
        columns,
        index=default,
        placeholder="Add any numeric column",
        key=make_key("metric"),
        persist_state="page",
    )
    aggregation = "mean"
    if metric:
        aggregation = right.selectbox(
            "Metric calculation",
            list(AGGREGATION_LABELS),
            format_func=AGGREGATION_LABELS.get,
            key=make_key("aggregation"),
            persist_state="page",
        )
    if metric in percentages and aggregation == "sum":
        st.caption("Adding up percentages rarely has a business meaning.")
    return metric, aggregation


# --------------------------------------------------------------------------
# Cards and notes
# --------------------------------------------------------------------------


def get_displays(
    currency: str | None, metric: str | None, aggregation: str, percentages: list[str]
) -> dict[KpiKey, Display]:
    displays = {key: Display(label) for key, label in KPI_LABELS.items()}
    for key in ("revenue", "average_order_value"):
        displays[key] = Display(KPI_LABELS[key], currency, decimals=2)
    if metric:
        is_count = aggregation == "count"
        displays["metric"] = Display(
            f"{AGGREGATION_LABELS[aggregation]} of {metric}",
            currency=None if is_count else column_roles.get_currency(metric),
            decimals=0 if is_count else 2,
            is_percentage=metric in percentages and not is_count,
        )
    return displays


def show_cards(
    selected: pd.DataFrame,
    roles: ColumnRoles,
    currency: str | None,
    metric: str | None,
    aggregation: str,
    displays: dict[KpiKey, Display],
    earlier: pd.DataFrame | None,
) -> list[KpiKey]:
    """Show a card per available KPI and explain the others."""
    results = kpis.calculate_kpis(selected, roles, currency)
    if metric:
        value = kpis.calculate_value(selected, "metric", aggregation)
        results["metric"] = kpis.Kpi(
            "metric", value, metric, "The selected rows have no values."
        )
    available = [key for key, kpi in results.items() if kpi.value is not None]
    for first in range(0, len(available), CARDS_PER_ROW):
        row = st.columns(CARDS_PER_ROW)
        for place, key in zip(row, available[first : first + CARDS_PER_ROW]):
            change = None
            if earlier is not None:
                before = kpis.calculate_value(earlier, key, aggregation)
                change = kpis.compare(results[key].value, before)
            with place.container(border=True):
                show_card(results[key], displays[key], change)
                if earlier is not None and change is None:
                    st.caption("The earlier period has no value to compare with.")

    missing = [kpi for kpi in results.values() if kpi.value is None]
    if missing:
        lines = [
            f"- {escape(displays[kpi.key].label)}: {escape(kpi.reason)}"
            for kpi in missing
        ]
        st.caption("**Not available**\n" + "\n".join(lines))
    return available


def show_card(kpi: kpis.Kpi, display: Display, change: kpis.Change | None) -> None:
    exact = format_value(kpi.value, display)
    shown = shorten_value(kpi.value, display)
    delta = format_change(change, display) if change else None
    is_flat = delta == NO_CHANGE
    st.metric(
        escape(display.label),
        shown,
        delta=delta,
        delta_color="off" if is_flat else "normal",
        delta_arrow="off" if is_flat else "auto",
        help=f"Exact value: {exact}" if shown != exact else None,
    )
    st.caption(f"Source: {escape(kpi.source)}")


def show_notes(
    df: pd.DataFrame,
    data: pd.DataFrame,
    selected: pd.DataFrame,
    roles: ColumnRoles,
    currency: str | None,
    period: Period | None,
    filters: kpis.Filters,
    cleaning_report: list[str],
) -> None:
    """Explain everything that affects the numbers above."""
    if kpis.has_repeated_totals(df, roles):
        st.warning(
            "Most orders show the same revenue on every line. The column may hold "
            "the total of the whole order, which would count it several times. If "
            "so, choose another revenue column, or quantity and unit price."
        )
    notes = []
    has_values = any(filters.values.values())
    if "amount" in data:
        notes += describe_amounts(kpis.count_amounts(selected), currency)
        if "order" in data:
            returned = kpis.count_returned_orders(selected)
            if returned:
                notes.append(
                    f"Orders do not include {count(returned, 'return')} (orders with a "
                    "negative total). This is judged on the complete order, before any "
                    "filter. Returns still reduce revenue."
                )
            if has_values:
                notes.append(
                    "Average order value covers only the order lines that match the "
                    "filters, not the full orders."
                )
    if period:
        undated = int(data["date"].isna().sum())
        if undated:
            effect = "left out of this period" if filters.start else "included above"
            notes.append(
                f"{count(undated, 'row')} without a date: {effect}, "
                "and never part of the trend."
            )
        if period.chosen and (
            period.chosen[1] > period.last or period.chosen[0] < period.first
        ):
            notes.append(
                "The chosen period is not fully covered: the data runs from "
                f"{format_range(period.first, period.last)}."
            )
    if any(change.startswith("Filled") for change in cleaning_report):
        notes.append(
            "Cleaning filled missing values, and the filled values are part of these "
            "figures. 'Unknown' is not counted as an order or customer. If an ID "
            "column holds numbers, convert it to text before filling."
        )
    if any("duplicate row" in change for change in cleaning_report):
        notes.append(
            "Cleaning removed duplicate rows. Genuine repeated order lines may be "
            "missing from these figures."
        )
    if notes:
        st.caption("**About these figures**\n" + "\n".join(f"- {n}" for n in notes))


def describe_amounts(coverage: kpis.AmountCoverage, currency: str | None) -> list[str]:
    """Explain which rows are part of revenue."""
    notes = []
    if coverage.with_amount < coverage.rows:
        unit = f"{currency} amounts" if currency else "amounts"
        gaps = []
        if coverage.only_other_currency:
            gaps.append(
                f"{coverage.only_other_currency:,} only in another currency"
            )
        if coverage.without_amount:
            gaps.append(f"{coverage.without_amount:,} without any amount")
        notes.append(
            f"Revenue and average order value use the {coverage.with_amount:,} of "
            f"{count(coverage.rows, 'row')} that have {unit} ({', '.join(gaps)}). "
            "Orders, customers and units sold still include all selected rows."
        )
    if currency is None and coverage.with_amount:
        notes.append("The currency is not known, so amounts are shown without one.")
    return notes


# --------------------------------------------------------------------------
# Charts
# --------------------------------------------------------------------------


def show_charts(
    df: pd.DataFrame,
    selected: pd.DataFrame,
    roles: ColumnRoles,
    period: Period | None,
    available: list[KpiKey],
    displays: dict[KpiKey, Display],
    aggregation: str,
) -> None:
    st.subheader("Charts")
    left, middle, right = st.columns(3)
    kpi = left.selectbox(
        "Show",
        available,
        format_func=lambda key: displays[key].label,
        key=make_key("chart-kpi"),
        persist_state="page",
    )
    if period:
        start, end = period.first, period.last
        if period.chosen:
            start, end = max(start, period.chosen[0]), min(end, period.chosen[1])
        days = (end - start).days
        grain = middle.selectbox(
            "Trend",
            list(GRAIN_LABELS),
            index=0 if days <= 62 else 1 if days <= 5 * 366 else 3,
            format_func=GRAIN_LABELS.get,
            # A new period starts with the most readable step again.
            key=make_key(f"grain-{start}-{end}"),
            persist_state="page",
        )
        show_trend(selected, kpi, grain, start, end, displays[kpi], aggregation)

    groups = get_group_columns(df, roles)
    if groups:
        group = right.selectbox(
            "Compare by", groups, key=make_key("group"), persist_state="page"
        )
        show_breakdown(selected, kpi, df[group], displays[kpi], aggregation)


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
        st.info(
            f"No comparison: it needs data from {format_date(dates[0])}, "
            f"but the data starts on {format_date(period.first)}."
        )
        return None, None
    mask = kpis.get_filter_mask(df, kpis.Filters(*dates, values), roles.date)
    return data[mask], dates


def get_group_columns(df: pd.DataFrame, roles: ColumnRoles) -> list[str]:
    """Return the columns to compare by, starting with the detected ones."""
    main = [c for c in (roles.category, roles.country, roles.product) if c]
    others = [
        column
        for column in analytics.get_category_columns(df)
        if not pd.api.types.is_datetime64_any_dtype(df[column])
    ]
    return list(dict.fromkeys(main + others))


def show_trend(
    selected: pd.DataFrame,
    kpi: KpiKey,
    grain: kpis.Grain,
    start: date,
    end: date,
    display: Display,
    aggregation: str,
    key: str = "kpi-trend-chart",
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
            "day": "%d %b %Y", "month": "%b %Y", "quarter": "Q%q %Y", "year": "%Y"
        }[grain]
    )
    if points <= 12:  # Few points: one label each, without invented dates between.
        chart.update_xaxes(
            tickvals=trend["period"],
            tickformat={
                "day": "%d %b", "month": "%b %Y", "quarter": "Q%q %Y", "year": "%Y"
            }[grain],
        )
    chart.update_yaxes(tickformat=axis_format(display), rangemode="tozero")
    chart.update_layout(margin_t=20)
    st.plotly_chart(chart, width="stretch", key=key)

    notes = []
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
    chart.update_layout(margin_t=20)
    st.plotly_chart(chart, width="stretch", key=key)


# --------------------------------------------------------------------------
# Formatting
# --------------------------------------------------------------------------


def format_value(value: float, display: Display) -> str:
    """Format a value, such as 'AED 1,234.50' or '12.5%'."""
    if display.is_percentage:
        return f"{100 * value:,.2f}%"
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
