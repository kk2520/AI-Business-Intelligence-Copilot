"""Parts shared by the analysis pages: header, export, path, tables."""

import re

import pandas as pd
import streamlit as st

from dashboard import kpi_view, toolbar
from dashboard.auth_view import write_audit
from dashboard.kpi_view import escape
from dashboard.navigation import go_to
from dashboard.report_view import EXCEL_TYPE, get_input
from dashboard.selection import (
    Selection, Source, choose_selection, show_table, to_csv_bytes,
)  # fmt: skip
from src import business, kpis
from src import report as reports
from src.report_excel import make_excel

MAX_LINES_SHOWN = 200


def open_page(
    name: str, source: Source, questions: list[str], sections: tuple[str, ...] = (),
    mode: str = "full", needs_revenue: bool = True,
) -> Selection | None:
    """Show title, actions and toolbar; return the selection when it can be analysed.

    Args:
        questions: Suggestions for the AI Copilot that fit the page.
        sections: The parts of the report that the Excel export of this page contains;
            empty when no part of the report shows the same figures as the page.
        mode: See show_toolbar().
    """
    buttons = open_header(name)
    selection = choose_selection(source, mode)
    with buttons:
        show_ask_ai(questions)
        if selection is not None:
            show_export(name, selection, sections)
    if selection is None:
        return None
    if needs_revenue and "amount" not in selection.data:
        st.info(
            "This page needs a revenue column, or both a quantity and a unit price column. "
            "Choose them under **Columns** above, or convert amounts that are stored as text."
        )
        left, right = st.columns(2)
        if left.button("Convert columns", width="stretch"):
            go_to("Cleaning")
        if right.button("Explore other metrics", width="stretch"):
            go_to("Explore")
        return None
    return selection


def open_header(name: str):
    """Show the title; return the place for the buttons, which need the filters first."""
    title, actions = st.columns([3, 2], vertical_alignment="center")
    title.title(name)
    return actions.container(horizontal=True, horizontal_alignment="right", key="page_actions")


# --------------------------------------------------------------------------
# Ask AI and Export
# --------------------------------------------------------------------------


def show_ask_ai(questions: list[str]) -> None:
    with st.popover("Ask AI", icon=":material/auto_awesome:", type="primary"):
        st.caption(
            "Opens the AI Copilot. It uses the period and filters chosen here, unless your "
            "question names others."
        )
        for question in questions:
            if st.button(question, key=f"ask-{question}", width="stretch"):
                st.session_state["copilot_question"] = question
                go_to("AI Copilot")
        if st.button("Ask something else", icon=":material/edit:", width="stretch"):
            go_to("AI Copilot")


def make_file_name(page: str, selection: Selection, ending: str) -> str:
    """Name the page, the period and whether filters are active."""
    parts = [page]
    if selection.dates:
        parts += [day.isoformat() for day in selection.dates]
    if any(selection.filters.values.values()):
        parts.append("filtered")
    return re.sub(r"[^A-Za-z0-9-]+", "_", "_".join(parts)).lower() + ending


def make_page_excel(page: str, selection: Selection, sections: tuple[str, ...]) -> bytes:
    """Return a workbook with the figures of a page; it states the period and filters."""
    made = reports.build_report(get_input(selection), page, sections)
    write_audit("page exported", page)
    return make_excel(made)


def show_export(page: str, selection: Selection, sections: tuple[str, ...]) -> None:
    with st.popover("Export", icon=":material/download:"):
        st.caption("The files contain the period and filters chosen on this page.")
        # The files are only made after a click, because large data takes some seconds.
        if sections:
            st.download_button(
                "This page as Excel", lambda: make_page_excel(page, selection, sections),
                make_file_name(page, selection, ".xlsx"), EXCEL_TYPE, width="stretch",
                key="export-excel",
            )  # fmt: skip
        rows = selection.source.data
        st.download_button(
            f"{len(selection.selected):,} filtered rows as CSV",
            lambda: to_csv_bytes(rows.loc[selection.selected.index]),
            make_file_name("rows", selection, ".csv"), "text/csv", width="stretch",
            key="export-rows",
        )  # fmt: skip
        if st.button("Full report as PDF or Excel", icon=":material/summarize:", width="stretch"):
            go_to("Executive Reports")


# --------------------------------------------------------------------------
# Path: All > UAE > Backpack
# --------------------------------------------------------------------------


def get_path(selection: Selection) -> list[tuple[str, str]]:
    """Return (column, value) for every column with exactly one chosen value, in order."""
    main, _ = toolbar.get_filter_columns(selection.source.data, selection.roles)
    values = selection.filters.values
    return [(column, values[column][0]) for column in main if len(values.get(column, ())) == 1]


def clear_values(columns: list[str]) -> None:
    for column in columns:
        toolbar.set_values(column, [])


def show_path(selection: Selection) -> None:
    """Show where the user is; every step leads back to that level."""
    path = get_path(selection)
    if not path:
        return
    columns = [column for column, _ in path]
    with st.container(horizontal=True, vertical_alignment="center", key="path"):
        st.button("All", type="tertiary", on_click=clear_values, args=(columns,), key="path-all")
        for position, (column, value) in enumerate(path):
            st.markdown("›", width="content")
            deeper = columns[position + 1 :]
            st.button(escape(value), type="tertiary", on_click=clear_values, args=(deeper,),
                      disabled=not deeper, key=f"path-{column}")  # fmt: skip


def get_next_column(selection: Selection) -> str | None:
    """Return what to split by next: market, then product; category when one is missing."""
    roles = selection.roles
    steps = [roles.country or roles.category, roles.product or roles.category]
    steps = [column for column in dict.fromkeys(steps) if column]
    chosen = dict(get_path(selection))
    return next((c for c in steps if c not in chosen), steps[-1] if steps else None)


# --------------------------------------------------------------------------
# Tables
# --------------------------------------------------------------------------


def show_group_table(selection: Selection, column: str, page: str) -> None:
    """Show revenue, share and change of every value of a column."""
    table = business.compare_groups(
        selection.selected, selection.source.data[column], "revenue", selection.earlier
    )
    names = {"category": column, "value": "Revenue", "share": "Share"}
    if selection.earlier is not None:
        names |= {"previous": "Earlier", "change_percent": "Change"}
    table["change_percent"] /= 100
    show_table(table, names, make_file_name(f"{page}_{column}", selection, ".csv"),
               ("share", "change_percent"))  # fmt: skip


def show_period_table(selection: Selection, step: kpis.Grain) -> None:
    """Show the main figures of every period."""
    columns = {"revenue": "Revenue", "orders": "Orders",
               "average_order_value": "Average order value", "units_sold": "Units"}  # fmt: skip
    table = pd.DataFrame()
    for kpi in columns:
        if business.calculate(selection.selected, selection.roles, kpi) is None:
            continue
        trend = kpis.calculate_trend(selection.selected, kpi, step, *selection.dates)
        if table.empty:
            table["period"] = trend["period"]
        table[kpi] = trend["value"]
    show_table(table, {"period": "Start of period"} | columns,
               make_file_name(f"sales_by_{step}", selection, ".csv"))  # fmt: skip


def show_order_lines(selection: Selection) -> None:
    """Show the rows of the dataset behind the figures."""
    rows = selection.source.data.loc[selection.selected.index]
    if len(rows) > MAX_LINES_SHOWN:
        st.caption(f"Showing the first {MAX_LINES_SHOWN} of {len(rows):,} rows. "
                   "**Export** at the top has all of them.")  # fmt: skip
    config = {
        name: st.column_config.NumberColumn(format="percent")
        for name in selection.source.percentages if name in rows
    }  # fmt: skip
    st.dataframe(rows.head(MAX_LINES_SHOWN), width="stretch", hide_index=True,
                 column_config=config)  # fmt: skip


def show_more_note(selection: Selection) -> None:
    """Say which rows the money figures leave out."""
    returned = kpis.count_returned_orders(selection.selected) if "order" in selection.data else 0
    if returned:
        st.caption(
            f"Orders do not include {kpi_view.count(returned, 'return')} (orders with a "
            "negative total). Returns still reduce revenue."
        )
