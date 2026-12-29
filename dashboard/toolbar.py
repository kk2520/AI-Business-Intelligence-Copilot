"""The filter toolbar at the top of every analysis page.

All pages share the same widgets, so a filter stays active when the page changes. Clicks
on charts and the path above them change the same filters; there is no second selection.
"""

import calendar
from datetime import date

import pandas as pd
import streamlit as st

from dashboard import kpi_view
from dashboard.kpi_view import Period, escape, make_key
from src import column_roles, kpis, periods
from src.column_roles import ColumnRoles

MAX_FILTER_VALUES = 10_000  # Longer lists would make the browser slow.
PRESET_LABELS = {
    "last_12_months": "Last 12 full months",
    "last_30_days": "Last 30 days",
    "last_month": "Last full month",
    "last_year": "Last full year",
    "all": "All data",
    "custom": "Custom dates",
}
COMPARISON_LABELS = {
    "previous": "Previous period",
    "last_year": "Same period last year",
    "none": "No comparison",
}


def show_toolbar(
    df: pd.DataFrame, percentages: list[str], mode: str = "full"
) -> tuple[ColumnRoles, str | None, Period | str | None, dict[str, tuple[str, ...]]]:
    """Show the toolbar and return the columns, currency, period and chosen values.

    Args:
        mode: "full", or "history" for forecasts. These need all the past they can get,
            so only the end of a ready-made period counts and nothing is compared.
    """
    with st.container(key="toolbar"):
        with st.container(horizontal=True, vertical_alignment="bottom", key="toolbar_row"):
            # The columns come first in the code because everything else needs them,
            # but their button is the last one in the row.
            main = st.container(horizontal=True, vertical_alignment="bottom", key="toolbar_main")
            with st.popover("Columns", icon=":material/view_column:", width="content"):
                roles, notes = kpi_view.choose_roles(df, percentages)
        with main:
            period = choose_period(df, roles, mode)
            values = choose_values(df, roles)
            currency = kpi_view.choose_currency(df, roles)
            st.button("Reset", icon=":material/restart_alt:", on_click=kpi_view.reset_filters,
                      help="Remove all filters and go back to the starting period.")  # fmt: skip
        show_chips(values)
    if notes:
        st.info("\n\n".join(notes))
    return roles, currency, period, values


# --------------------------------------------------------------------------
# Period
# --------------------------------------------------------------------------


def choose_period(df: pd.DataFrame, roles: ColumnRoles, mode: str) -> Period | str | None:
    """Return the chosen period, None without dates, or 'incomplete'."""
    span = kpis.get_date_span(df[roles.date]) if roles.date else None
    if span is None:
        st.caption("Choose a date column under **Columns** to see trends.")
        return None
    first, last = span
    ranges = {
        preset: kpis.get_preset_range(preset, first, last)
        for preset in PRESET_LABELS
        if preset != "custom"
    }
    options = [p for p in PRESET_LABELS if p in ("all", "custom") or ranges[p]]
    default = "last_12_months" if periods.get_default_period(first, last) else "all"
    preset = st.selectbox(
        "Period", options, options.index(default), format_func=PRESET_LABELS.get, width=180,
        help=f"The data covers {kpi_view.format_range(first, last)}. Periods count back from "
        "the newest date in the data, not from today.",
        key=make_key("period"), persist_state="session",
    )  # fmt: skip
    # Kept for the chip of a month that was chosen in a chart.
    st.session_state["kpi_is_default_period"] = preset == default
    if preset == "all":
        if mode == "full":
            st.selectbox("Compare with", ["No earlier data"], disabled=True, width=180,
                         help="Choose a shorter period to compare it with an earlier one.",
                         key=make_key("no-comparison"))  # fmt: skip
        return Period(first, last)
    if preset == "custom":
        month_end = calendar.monthrange(last.year, last.month)[1]
        chosen = st.date_input(
            "Dates",
            value=(first, last),
            # Whole months can be chosen even if nothing happened on the edges.
            min_value=first.replace(day=1),
            max_value=last.replace(day=month_end),
            quick_select_options=False, width=230, key=make_key("dates"), persist_state="session",
        )  # fmt: skip
        if len(chosen) != 2:  # Only the start has been clicked so far.
            return "incomplete"
    else:
        chosen = ranges[preset]
    if mode == "history":
        start = chosen[0] if preset == "custom" and not get_zoom() else first
        return Period(first, last, (start, chosen[1]))
    comparison = st.selectbox(
        "Compare with", list(COMPARISON_LABELS), format_func=COMPARISON_LABELS.get, width=180,
        key=make_key("comparison"), persist_state="session",
    )  # fmt: skip
    return Period(first, last, tuple(chosen), comparison)


def zoom_to(start: date, end: date, is_last_year: bool = False) -> None:
    """Show only the dates that were clicked in a chart; the chip leads back.

    Args:
        is_last_year: True keeps comparing with the year before.
    """
    state = st.session_state
    keys = [make_key(name) for name in ("period", "dates", "comparison")]
    if "kpi_zoom" not in state:
        state["kpi_zoom"] = {key: state[key] for key in keys if key in state}
    state[keys[0]], state[keys[1]] = "custom", (start, end)
    if is_last_year:
        state[keys[2]] = "last_year"


def zoom_out() -> None:
    st.session_state.update(st.session_state.pop("kpi_zoom"))


def get_zoom() -> tuple[date, date] | None:
    """Return the clicked dates while they are still the chosen period."""
    state = st.session_state
    if "kpi_zoom" not in state:
        return None
    dates = state.get(make_key("dates"), ())
    if state.get(make_key("period")) != "custom" or len(dates) != 2:
        state.pop("kpi_zoom")  # The user chose another period in the toolbar.
        return None
    return dates


def name_dates(start: date, end: date) -> str:
    """Return 'Mar 2025' for a whole month and the dates for anything else."""
    is_month = start.day == 1 and end.day == calendar.monthrange(start.year, start.month)[1]
    if is_month and (start.year, start.month) == (end.year, end.month):
        return f"{start:%b %Y}"
    return kpi_view.format_date(start) if start == end else kpi_view.format_range(start, end)


# --------------------------------------------------------------------------
# Values of columns
# --------------------------------------------------------------------------


def get_filter_columns(df: pd.DataFrame, roles: ColumnRoles) -> tuple[list[str], list[str]]:
    """Return the detected columns, market first, and the others that can be added."""
    main = [c for c in (roles.country, roles.category, roles.product) if c]
    found = kpi_view.remember_columns(
        ("options", "category"), lambda: column_roles.get_role_options(df, "category")
    )
    others = [column for (column,) in found if column not in main]
    return list(dict.fromkeys(main)), others


def choose_values(df: pd.DataFrame, roles: ColumnRoles) -> dict[str, tuple[str, ...]]:
    """Show the market in the toolbar and all other columns behind a button."""
    main, others = get_filter_columns(df, roles)
    selected = {}
    if main:
        selected |= choose_column_values(df, main[0], width=170)
    if len(main) > 1 or others:
        with st.popover("More filters", icon=":material/tune:", width="content"):
            for column in main[1:]:
                selected |= choose_column_values(df, column)
            extra = []
            if others:
                extra = st.multiselect(
                    "Other columns", others, placeholder="Add a column to filter by",
                    key=make_key("more"), persist_state="session",
                )  # fmt: skip
            for column in extra:
                selected |= choose_column_values(df, column)
    return selected


def choose_column_values(
    df: pd.DataFrame, column: str, width: int | str = "stretch"
) -> dict[str, tuple[str, ...]]:
    options = kpi_view.remember_columns(
        ("values", column), lambda: kpis.get_filter_options(df[column])
    )
    if len(options) > MAX_FILTER_VALUES:
        st.caption(
            f"{escape(column)} has {len(options):,} different values, "
            "which is too many for a filter."
        )
        return {}
    chosen = st.multiselect(
        escape(column), options, placeholder="All", width=width,
        key=make_key(f"values-{column}"), persist_state="session",
    )  # fmt: skip
    return {column: tuple(chosen)}


def set_values(column: str, chosen: list[str]) -> None:
    """Change a filter from outside the toolbar, such as from a chart."""
    st.session_state[make_key(f"values-{column}")] = chosen


def toggle_value(column: str, value: str) -> None:
    """Filter to one value; choosing the only active value again removes the filter."""
    current = st.session_state.get(make_key(f"values-{column}"), [])
    set_values(column, [] if list(current) == [value] else [value])


def show_chips(values: dict[str, tuple[str, ...]]) -> None:
    """Show every active filter as a button that removes it."""
    zoom = get_zoom()
    active = {column: chosen for column, chosen in values.items() if chosen}
    if not active and not zoom:
        return
    with st.container(horizontal=True, key="chips"):
        if zoom:
            st.button(name_dates(*zoom), icon=":material/close:", key="chip-zoom",
                      on_click=zoom_out, help="Go back to the earlier period")  # fmt: skip
        for column, chosen in active.items():
            text = ", ".join(chosen) if len(chosen) <= 2 else f"{len(chosen)} selected"
            st.button(escape(f"{column}: {text}"), icon=":material/close:", key=f"chip-{column}",
                      on_click=set_values, args=(column, []), help="Remove this filter")  # fmt: skip
