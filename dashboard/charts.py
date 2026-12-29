"""The two charts of every analysis page: a trend with the earlier period, and bars.

Both react to a click. A click changes the filters of the toolbar, so everything else on
the page follows.
"""

import calendar
from collections.abc import Callable
from datetime import date

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from dashboard import kpi_view, toolbar
from dashboard.cards import format_delta, get_comparison_name
from dashboard.chart_style import (
    CHART_COLOR, EARLIER_COLOR, FADED_COLOR, get_label_formats, style_chart,
)  # fmt: skip
from dashboard.kpi_view import GRAIN_LABELS, Display, escape
from dashboard.selection import Selection, remember
from src import business, kpis, periods

MAX_BARS = 10
MAX_NAME = 26  # Longer names are shortened next to the bars; hovering shows them.
DATE_FORMATS = {
    "day": "%d %b %Y", "week": "Week of %d %b %Y", "month": "%b %Y", "quarter": "", "year": "%Y",
}  # fmt: skip


def get_chart_key(name: str) -> str:
    """Return a key that changes with every click, so that no old mark stays behind."""
    return f"{name}-{st.session_state.get('chart_clicks', 0)}"


def read_click(key: str) -> dict | None:
    """Return the clicked point and prepare the chart for the next click."""
    points = st.session_state[key]["selection"]["points"]
    st.session_state["chart_clicks"] = st.session_state.get("chart_clicks", 0) + 1
    return points[0] if points else None


# --------------------------------------------------------------------------
# Trend
# --------------------------------------------------------------------------


def name_period(day: pd.Timestamp, step: str) -> str:
    if step == "quarter":
        return f"Q{day.quarter} {day.year}"
    return day.strftime(DATE_FORMATS[step])


def make_tick_names(days: pd.Series, step: str) -> list[str]:
    """Return short names; the year stands below the first one and below every January."""
    if step in ("year", "quarter"):
        return [name_period(day, step) for day in days]
    names, year = [], None
    for day in days:
        name = day.strftime("%b" if step == "month" else "%d %b")
        names.append(name if day.year == year else f"{name}<br>{day.year}")
        year = day.year
    return names


def get_period_end(start: date, step: str) -> date:
    """Return the last day of the day, week, month, quarter or year that starts here."""
    return pd.Period(start, freq=kpis.GRAIN_CODES[step]).end_time.date()


def zoom_into_point(key: str, step: str, dates: tuple[date, date], is_last_year: bool) -> None:
    point = read_click(key)
    if point is None or point.get("curve_number"):  # Only the current period, curve 0.
        return
    start = pd.Timestamp(point["x"]).date()
    end = get_period_end(start, step)
    # A period at the edge of the selection stays within it.
    toolbar.zoom_to(max(start, dates[0]), min(end, _last_choice(dates[1])), is_last_year)


def _last_choice(day: date) -> date:
    """The toolbar allows dates up to the end of the last month."""
    return day.replace(day=calendar.monthrange(day.year, day.month)[1])


def show_trend(
    selection: Selection, kpi: kpis.KpiKey, display: Display, name: str,
    step: kpis.Grain | None = None, height: int = 300,
) -> None:
    """Show a KPI over time: this period in solid blue, the earlier one dashed in grey."""
    if not selection.dates:
        st.info("Choose a date column under **Columns** to see a trend.")
        return
    start, end = selection.dates
    step = step or periods.choose_step(start, end)
    count = kpis.count_periods(start, end, step)
    if count > kpi_view.MAX_TREND_POINTS:
        st.info(f"{count:,} points are too many to show. Choose a longer step.")
        return
    now = kpis.calculate_trend(selection.selected, kpi, step, start, end)
    before = None
    if selection.earlier is not None:
        before = kpis.calculate_trend(selection.earlier, kpi, step, *selection.earlier_dates)
        # The first month is drawn above the first month, and so on.
        before = before.reindex(range(len(now)))
    if len(now) == 1:
        st.info(f"Only one {step} is selected, so there is no trend to show.")
        return

    chart = go.Figure()
    chart.add_scatter(
        x=now["period"], y=now["value"], name="This period", mode="lines+markers",
        line={"color": CHART_COLOR, "width": 2.5},
        marker={"size": 8 if count <= 62 else 5,
                "symbol": ["circle" if done else "circle-open" for done in now["is_complete"]]},
        customdata=[[text] for text in _describe_points(now, before, step, display)],
        hovertemplate="%{customdata[0]}<extra></extra>",
    )  # fmt: skip
    if before is not None:
        label = get_comparison_name(selection).removeprefix("vs ").capitalize()
        chart.add_scatter(
            x=now["period"], y=before["value"], name=label, mode="lines",
            line={"color": EARLIER_COLOR, "width": 2, "dash": "dash"},
            customdata=[["" if pd.isna(d) else name_period(d, step)] for d in before["period"]],
            hovertemplate=f"%{{customdata[0]}}<br>%{{y:{kpi_view.value_format(display)}}}"
            "<extra></extra>",
        )  # fmt: skip
    if count <= 14:
        chart.update_xaxes(tickvals=now["period"], ticktext=make_tick_names(now["period"], step),
                           tickangle=0)  # fmt: skip
    chart.update_yaxes(title=kpi_view.axis_title(display), rangemode="tozero",
                       tickformat=kpi_view.axis_format(display))  # fmt: skip
    chart.update_layout(showlegend=before is not None, clickmode="event+select",
                        legend={"orientation": "h", "y": 1.12, "x": 0})  # fmt: skip
    key = get_chart_key(name)
    is_last_year = get_comparison_name(selection) == "vs last year"
    st.plotly_chart(
        style_chart(chart, height), width="stretch", key=key, selection_mode="points",
        on_select=lambda: zoom_into_point(key, step, (start, end), is_last_year),
        config={"displayModeBar": False},
        alt=f"{GRAIN_LABELS[step]} trend of {display.label}",
    )  # fmt: skip
    notes = ["Click a point to look at that period only."]
    if not now["is_complete"].all():
        notes.append("Hollow points are incomplete periods.")
    if now["value"].isna().any():
        notes.append("Gaps are periods without a value.")
    st.caption(" ".join(notes))


def _describe_points(
    now: pd.DataFrame, before: pd.DataFrame | None, step: str, display: Display
) -> list[str]:
    """Return the hover text of every point: period, value and change."""
    texts = []
    for position, row in now.iterrows():
        if pd.isna(row["value"]):
            texts.append("")
            continue
        lines = [f"<b>{name_period(row['period'], step)}</b>",
                 kpi_view.format_value(row["value"], display)]  # fmt: skip
        if before is not None and pd.notna(before["value"].iloc[position]):
            earlier = before.iloc[position]
            change = kpis.compare(row["value"], earlier["value"])
            lines.append(f"{format_delta(change, display)} vs {name_period(earlier['period'], step)}"
                         f" ({kpi_view.format_value(earlier['value'], display)})")  # fmt: skip
        if not row["is_complete"]:
            lines.append("Incomplete period")
        texts.append("<br>".join(lines))
    return texts


# --------------------------------------------------------------------------
# Bars
# --------------------------------------------------------------------------


def filter_by_bar(key: str, column: str) -> None:
    point = read_click(key)
    if point is not None:
        toolbar.toggle_value(column, point["customdata"][1])


def filter_by_label(key: str, column: str) -> None:
    """The same for charts whose bars carry the value as their label."""
    point = read_click(key)
    if point is not None:
        toolbar.toggle_value(column, str(point["y"]))


def is_filterable(selection: Selection, column: str) -> bool:
    """Return True when the toolbar always has a filter for this column."""
    df = selection.source.data
    main, _ = toolbar.get_filter_columns(df, selection.roles)
    return column in main and df[column].nunique() <= toolbar.MAX_FILTER_VALUES


def show_simple_bars(
    values: pd.Series, display: Display, key: str, alt: str,
    on_select: Callable[[], None] | None = None,
) -> None:
    """Show one bar for every entry of a series, in its order, with the name as label."""
    names = [str(name) for name in values.index]
    chart = go.Figure(go.Bar(
        x=values, y=names, orientation="h", marker_color=CHART_COLOR,
        texttemplate=get_label_formats(values, display.is_percentage),
        textposition="outside", cliponaxis=False,
        customdata=[[kpi_view.format_value(value, display)] for value in values],
        hovertemplate="%{y}: %{customdata[0]}<extra></extra>",
    ))  # fmt: skip
    chart.update_yaxes(type="category", autorange="reversed", tickvals=names,
                       ticktext=[shorten(name).replace("<", "&lt;") for name in names])  # fmt: skip
    low, high = min(0, values.min()), max(0, values.max())
    room = 0.16 * (high - low)  # For the labels next to the bars
    chart.update_xaxes(title=kpi_view.axis_title(display), tickformat=kpi_view.axis_format(display),
                       range=[low - (room if low < 0 else 0), high + room], nticks=5)  # fmt: skip
    chart.update_layout(bargap=0.35, clickmode="event+select")
    options = {"on_select": on_select, "selection_mode": "points"} if on_select else {}
    st.plotly_chart(
        style_chart(chart, 90 + 27 * max(len(values), 4)), width="stretch", key=key,
        config={"displayModeBar": False}, alt=alt, **options,
    )  # fmt: skip


def shorten(name: str) -> str:
    return name if len(name) <= MAX_NAME else f"{name[: MAX_NAME - 1]}…"


def show_bars(
    selection: Selection, kpi: kpis.KpiKey, column: str, display: Display, name: str,
    limit: int = MAX_BARS,
) -> None:
    """Show the strongest groups. A click filters the page; the other bars stay visible."""
    chosen = selection.filters.values.get(column, ())
    rows = selection.without(column)
    labels = selection.source.data[column]
    table = remember(rows, f"bars-{column}-{kpi}", lambda: business.compare_groups(
        rows.selected, labels, kpi, rows.earlier
    ))  # fmt: skip
    if table.empty:
        st.info("No group has a value in this selection.")
        return
    # Chosen values stay visible, even when they are not among the strongest.
    shown = table[(table.index < limit) | table["category"].isin(chosen)]
    colors = [
        CHART_COLOR if not chosen or item in chosen else FADED_COLOR for item in shown["category"]
    ]
    chart = go.Figure(go.Bar(
        x=shown["value"], y=shown["category"], orientation="h", marker_color=colors,
        texttemplate=get_label_formats(shown["value"], display.is_percentage),
        textposition="outside", cliponaxis=False,
        customdata=[[text, item] for text, item in
                    zip(_describe_bars(shown, selection, display), shown["category"])],
        hovertemplate="%{customdata[0]}<extra></extra>",
    ))  # fmt: skip
    # "category" keeps labels such as "2024" from being treated as numbers.
    chart.update_yaxes(type="category", autorange="reversed", tickvals=shown["category"],
                       ticktext=[shorten(item).replace("<", "&lt;") for item in shown["category"]])  # fmt: skip
    low, high = min(0, shown["value"].min()), max(0, shown["value"].max())
    room = 0.16 * (high - low)  # For the labels next to the bars
    chart.update_xaxes(title=kpi_view.axis_title(display), tickformat=kpi_view.axis_format(display),
                       range=[low - (room if low < 0 else 0), high + room], nticks=5)  # fmt: skip
    chart.update_layout(bargap=0.35, clickmode="event+select")
    is_clickable = is_filterable(selection, column)
    options = {}
    key = get_chart_key(name)
    if is_clickable:
        options = {"on_select": lambda: filter_by_bar(key, column), "selection_mode": "points"}
    st.plotly_chart(
        style_chart(chart, 90 + 27 * max(len(shown), 4)), width="stretch", key=key,
        config={"displayModeBar": False}, alt=f"{display.label} by {column}", **options,
    )  # fmt: skip
    notes = []
    if len(table) > len(shown):
        notes.append(f"Showing the top {limit} of {len(table):,}.")
    if is_clickable:
        notes.append("Click a bar to filter the page, and again to undo it.")
    if kpi in ("orders", "customers"):
        notes.append("An order or customer in several groups counts in each of them.")
    st.caption(" ".join(notes))


def _describe_bars(table: pd.DataFrame, selection: Selection, display: Display) -> list[str]:
    """Return the hover text of every bar: name, value, share, change and period."""
    texts = []
    for row in table.itertuples():
        lines = [f"<b>{str(row.category).replace('<', '&lt;')}</b>",
                 kpi_view.format_value(row.value, display)]  # fmt: skip
        if pd.notna(row.share):
            lines.append(f"{row.share:.1%} of the total")
        change = kpis.compare(row.value, None if pd.isna(row.previous) else row.previous)
        if change is not None:
            lines.append(f"{format_delta(change, display)} {get_comparison_name(selection)}")
        if selection.dates:
            lines.append(kpi_view.format_range(*selection.dates))
        texts.append("<br>".join(lines))
    return texts


def show_bar_card(
    selection: Selection, kpi: kpis.KpiKey, column: str, display: Display, name: str,
    limit: int = MAX_BARS,
) -> None:
    with st.container(key=f"card_{name}", height="stretch"):
        st.subheader(f"{escape(display.label)} by {escape(column)}")
        show_bars(selection, kpi, column, display, name, limit)
