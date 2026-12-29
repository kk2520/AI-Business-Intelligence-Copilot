"""The selection that all analysis pages work with, and small shared pieces."""

import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date
from typing import Any

import pandas as pd
import streamlit as st

from dashboard import kpi_view
from dashboard.kpi_view import Display, Period
from dashboard.toolbar import show_toolbar
from src import kpis
from src.column_roles import ColumnRoles

MAX_REMEMBERED = 8  # Selections per session


@dataclass(frozen=True)
class Source:
    """The dataset that all pages use, after conversions and cleaning."""

    name: str
    data: pd.DataFrame
    percentages: list[str]
    version: tuple  # Changes with every new file, conversion or cleaning.
    cleaning_report: list[str]
    changes: tuple[str, ...] = ()  # Conversions and cleaning, in words.


@dataclass(frozen=True)
class Selection:
    """The rows and columns chosen in the toolbar."""

    source: Source
    roles: ColumnRoles
    currency: str | None
    data: pd.DataFrame  # Prepared values of the complete dataset.
    selected: pd.DataFrame  # The rows that match the filters.
    earlier: pd.DataFrame | None  # The period to compare with.
    earlier_dates: tuple[date, date] | None
    period: Period | None
    filters: kpis.Filters

    @property
    def dates(self) -> tuple[date, date] | None:
        """The dates covered by the selection, within the dates of the data."""
        if not self.period:
            return None
        first, last = self.period.first, self.period.last
        if self.period.chosen:
            first = max(first, self.period.chosen[0])
            last = min(last, self.period.chosen[1])
        return first, last

    @property
    def wants_comparison(self) -> bool:
        """False when the user switched the comparison off, or without dates."""
        if self.period is None:
            return False
        return self.period.chosen is None or self.period.comparison != "none"

    @property
    def undated(self) -> pd.DataFrame:
        """Rows that match every filter except the dates, for customer history."""
        filters = kpis.Filters(values=self.filters.values)
        return self.data[kpis.get_filter_mask(self.source.data, filters)]

    def without(self, column: str) -> "Selection":
        """The same selection without the filter on one column.

        A chart that was clicked keeps all its bars this way and only highlights the
        chosen ones.
        """
        if not self.filters.values.get(column):
            return self
        values = {c: v for c, v in self.filters.values.items() if c != column}
        filters = replace(self.filters, values=values)
        df, date_column = self.source.data, self.roles.date
        earlier = self.earlier
        if self.earlier_dates:
            before = kpis.Filters(*self.earlier_dates, values)
            earlier = self.data[kpis.get_filter_mask(df, before, date_column)]
        selected = self.data[kpis.get_filter_mask(df, filters, date_column)]
        return replace(self, filters=filters, selected=selected, earlier=earlier)

    def describe(self) -> str:
        parts = [f"{len(self.selected):,} of {len(self.data):,} rows"]
        if self.dates:
            parts.append(kpi_view.format_range(*self.dates))
        for column, chosen in self.filters.values.items():
            if chosen:
                parts.append(f"{column}: {', '.join(chosen)}")
        return " | ".join(parts)


def use_stored_dataset(name: str, data: pd.DataFrame) -> None:
    """Make a sample, a table or a query result the dataset of all pages."""
    state = st.session_state
    number = state.get("stored_number", 0) + 1
    state["stored_number"] = number
    state["stored_dataset"] = (number, name, data)
    state.pop("upload", None)
    # A new key empties the upload field.
    state["uploader_number"] = state.get("uploader_number", 0) + 1


def choose_selection(source: Source, mode: str = "full") -> Selection | None:
    """Show the filter toolbar and return the selection, or None if there is nothing.

    See show_toolbar() for the modes.
    """
    df = source.data
    if df.empty:
        st.warning("There are no rows left. Go back to the original data.")
        return None
    kpi_view.reset_when_data_changed(source.version)
    roles, currency, period, values = show_toolbar(df, source.percentages, mode)
    if period == "incomplete":
        st.info("Choose an end date to continue.")
        return None

    start, end = period.chosen if period and period.chosen else (None, None)
    st.session_state["kpi_has_filters"] = bool(
        any(values.values())
        or (period and not st.session_state["kpi_is_default_period"])
    )
    is_filled = any("with Unknown" in change for change in source.cleaning_report)
    data = prepare(source, roles, currency, ("Unknown",) if is_filled else ())
    filters = kpis.Filters(start, end, values)
    selected = data[kpis.get_filter_mask(df, filters, roles.date)]
    if not len(selected):  # ".empty" is also true without usable columns.
        st.warning("No rows match these filters. Change or reset them.")
        return None
    earlier, earlier_dates = kpi_view.get_earlier(df, data, roles, period, values)
    selection = Selection(
        source, roles, currency, data, selected, earlier, earlier_dates, period, filters
    )
    note = f"{len(selected):,} of {len(data):,} rows selected"
    if selection.dates:
        note += f" | {kpi_view.format_range(*selection.dates)}"
    if earlier_dates:
        note += f" | Changes are compared with {kpi_view.format_range(*earlier_dates)}"
    st.caption(note)
    if kpis.has_repeated_totals(df, roles):
        st.warning(
            "Most orders show the same revenue on every line. The column may hold the "
            "total of the whole order, which would count it several times. If so, choose "
            "another revenue column under **Columns**, or quantity and unit price."
        )
    return selection


def prepare(
    source: Source, roles: ColumnRoles, currency: str | None, ignored: tuple[str, ...]
) -> pd.DataFrame:
    """Prepare the data once per dataset; every page reuses the result."""
    key = (source.version, roles, currency, ignored)
    saved = st.session_state.get("prepared_data")
    if saved is None or saved[0] != key:
        data = kpis.prepare_data(source.data, roles, currency, ignored_ids=ignored)
        saved = (key, data)
        st.session_state["prepared_data"] = saved
    return saved[1]


def remember(selection: Selection, name: str, calculate: Callable[[], Any]) -> Any:
    """Return a result from this session, or calculate and keep it.

    The key holds everything the result depends on, so a filter that was used before is
    fast. Results belong to one session and are dropped when the data changes. They must
    not be modified.
    """
    filters = selection.filters
    chosen = tuple(sorted((c, v) for c, v in filters.values.items() if v))
    key = (
        selection.source.version, selection.roles, selection.currency, filters.start,
        filters.end, chosen, selection.earlier_dates, selection.wants_comparison,
    )  # fmt: skip
    results = st.session_state.setdefault("page_results", {})
    if key not in results:
        if len(results) >= MAX_REMEMBERED:
            results.pop(next(iter(results)))  # The oldest
        results[key] = {}
    if name not in results[key]:
        results[key][name] = calculate()
    return results[key][name]


# --------------------------------------------------------------------------
# Small pieces of interface used by several pages
# --------------------------------------------------------------------------


def money(currency: str | None, label: str = "Revenue") -> Display:
    return Display(label, currency, decimals=2)


def number(label: str, decimals: int = 0) -> Display:
    return Display(label, None, decimals)


def percent(label: str) -> Display:
    return Display(label, is_percentage=True)


def show_metrics(
    metrics: list[tuple[Display, float | None, float | None, str]], per_row: int = 4
) -> None:
    """Show cards from (display, value, earlier value, explanation)."""
    if not metrics:
        return
    # The key only gives the cards the style that lets them wrap on narrow screens.
    key = re.sub(r"[^a-z]+", "_", metrics[0][0].label.lower())
    for first in range(0, len(metrics), per_row):
        shown_metrics = metrics[first : first + per_row]
        row = st.container(key=f"cards_{key}_{first}").columns(len(shown_metrics))
        for place, metric in zip(row, shown_metrics):
            display, value, before, explanation = metric
            shown, delta = "Not available", None
            if value is not None:
                shown = fit_on_card(value, display)
                exact = kpi_view.format_value(value, display)
                if shown != exact:
                    explanation = f"Exact value: {exact}. {explanation}"
                change = kpis.compare(value, before)
                delta = kpi_view.format_change(change, display) if change else None
            is_flat = delta == kpi_view.NO_CHANGE
            place.metric(
                kpi_view.escape(display.label), shown, delta=delta, border=True,
                delta_color="off" if is_flat else "normal",
                delta_arrow="off" if is_flat else "auto",
                help=explanation or None, height="stretch",
            )  # fmt: skip


def fit_on_card(value: float, display: Display) -> str:
    """Shorten amounts with a currency, which would not fit on a narrow card."""
    if not display.currency or abs(value) < 10_000:
        return kpi_view.shorten_value(value, display)
    if abs(value) < 1_000_000:
        return kpi_view.format_value(value, replace(display, decimals=0))
    return kpi_view.format_value(value / 1_000_000, replace(display, decimals=2)) + "M"


def show_table(
    table: pd.DataFrame, names: dict[str, str], file_name: str,
    percentages: tuple[str, ...] = (), rows: int = 100,
) -> None:
    """Show the first rows of a table and offer the complete table as a CSV file."""
    shown = table[[c for c in names if c in table]].rename(columns=names)
    config = {}
    for column, name in names.items():
        if column in percentages:
            config[name] = "percent"  # These two are formatted by style_numbers().
        elif column in table and pd.api.types.is_numeric_dtype(table[column]):
            config[name] = "number"
        elif column in table and pd.api.types.is_datetime64_any_dtype(table[column]):
            config[name] = st.column_config.DateColumn(format="D MMM YYYY")
    if len(shown) > rows:
        st.caption(f"Showing {rows:,} of {len(shown):,} rows. The download has all of them.")
    st.dataframe(
        style_numbers(shown.head(rows), config), width="stretch", hide_index=True,
        column_config={name: c for name, c in config.items() if not isinstance(c, str)},
    )  # fmt: skip
    st.download_button(
        "Download as CSV", to_csv_bytes(shown), file_name, "text/csv",
        key=f"download-{file_name}",
    )  # fmt: skip


def style_numbers(table: pd.DataFrame, config: dict):
    """Show 1,234 or 1,234.50 or 12.3%, the same in a whole column; sorting still works."""
    # Adding zero turns -0.0 into 0.0.
    formats = {
        name: lambda value: f"{round(value, 3) + 0.0:,.1%}"
        for name, kind in config.items() if kind == "percent"
    }  # fmt: skip
    for name in [name for name, kind in config.items() if kind == "number"]:
        values = pd.to_numeric(table[name]).dropna()
        formats[name] = "{:,.0f}" if (values % 1 == 0).all() else "{:,.2f}"
    return table.style.format(formats, na_rep="")


def to_csv_bytes(table: pd.DataFrame) -> bytes:
    """Return CSV bytes that Excel opens correctly and does not run as formulas."""
    safe = table.copy()
    for column in safe.columns[[not pd.api.types.is_numeric_dtype(t) for t in safe.dtypes]]:
        # Excel would run a product called "=HYPERLINK(...)" as a formula.
        safe[column] = safe[column].map(
            lambda v: f"'{v}" if isinstance(v, str) and v[:1] in "=+-@\t\r" and v else v
        )
    return safe.to_csv(index=False).encode("utf-8-sig")
