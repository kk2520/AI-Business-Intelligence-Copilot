"""The Sales page: what was sold, where, when and why it changed."""

import streamlit as st

from dashboard.cards import make_card, make_custom_card, show_cards
from dashboard.charts import show_bars, show_trend
from dashboard.kpi_view import GRAIN_LABELS, escape, make_key
from dashboard.page_parts import (
    get_next_column, get_path, open_page, show_group_table, show_more_note, show_order_lines,
    show_path, show_period_table,
)  # fmt: skip
from dashboard.selection import Selection, Source, money, number, percent, remember
from src import business, insights, kpis, periods

QUESTIONS = [
    "Why did sales decrease this month?",
    "Compare this month with the previous month.",
    "Which country contributes the most revenue?",
]


@st.fragment
def show_sales_page(source: Source) -> None:
    selection = open_page("Sales", source, QUESTIONS, ("kpis", "sales", "markets"))
    if selection is None:
        return
    show_kpis(selection)
    show_drivers(selection)
    kpi, step = choose_measure(selection)
    display = get_measures(selection)[kpi]
    show_path(selection)
    with st.container(key="wrap_main"):
        left, right = st.columns([3, 2])
        with left.container(key="card_trend", height="stretch"):
            st.subheader(f"{display.label} over time")
            show_trend(selection, kpi, display, "sales-trend", step, height=330)
        with right.container(key="card_breakdown", height="stretch"):
            show_breakdown(selection, kpi, display)
    with st.container(key="card_table"):
        show_details(selection, step)


def get_return_rate(rows) -> float | None:
    return business.summarise_returns(rows).value_rate


def show_kpis(selection: Selection) -> None:
    currency = selection.currency
    show_cards(selection, remember(selection, "sales", lambda: [
        make_card(selection, "revenue", money(currency, "Net revenue")),
        make_card(selection, "gross_revenue", money(currency, "Gross revenue")),
        make_card(selection, "orders", number("Orders")),
        make_card(selection, "average_order_value", money(currency, "Average order value")),
        make_custom_card(selection, percent("Share returned"), get_return_rate,
                         "Returned value ÷ gross revenue", "down",
                         reason="There is no positive revenue in this selection."),
    ]), "sales")  # fmt: skip
    with st.expander("More figures"):
        returned = "Orders with a negative total"
        show_cards(selection, remember(selection, "sales_more", lambda: [
            make_card(selection, "returns_value", money(currency, "Returned value")),
            make_custom_card(
                selection, number("Returned orders"),
                lambda rows: business.summarise_returns(rows).returned_orders, returned, "down",
                source=selection.roles.order or "", reason="Needs an order ID column.",
            ),
            make_card(selection, "units_sold", number("Units sold")),
        ]), "sales_more")  # fmt: skip
        show_more_note(selection)


def show_drivers(selection: Selection) -> None:
    """Explain a change of revenue."""
    if selection.earlier is None:
        return
    drivers = business.explain_revenue_change(selection.selected, selection.earlier)
    if drivers is None:
        return
    amount = lambda value: insights.format_money(value, selection.currency)  # noqa: E731
    text = (
        f"**Why revenue changed by {amount(drivers.change)}:** "
        f"the number of orders accounts for {amount(drivers.from_orders)} and the "
        f"average order value for {amount(drivers.from_order_value)}."
    )
    if abs(drivers.from_other) >= 0.01:
        text += f" Rows without an order ID account for {amount(drivers.from_other)}."
    st.info(text)


def get_measures(selection: Selection) -> dict:
    """Return the measures that have a value in this selection."""
    currency = selection.currency
    options = {
        "revenue": money(currency, "Net revenue"),
        "gross_revenue": money(currency, "Gross revenue"),
        "returns_value": money(currency, "Returned value"),
        "orders": number("Orders"),
        "average_order_value": money(currency, "Average order value"),
        "units_sold": number("Units sold"),
    }
    return {
        kpi: display for kpi, display in options.items()
        if business.calculate(selection.selected, selection.roles, kpi) is not None
    }  # fmt: skip


def choose_measure(selection: Selection) -> tuple[kpis.KpiKey, kpis.Grain]:
    """Let the user choose what the two charts show, and in which steps."""
    options = get_measures(selection)
    with st.container(horizontal=True, vertical_alignment="bottom", key="chart_options"):
        kpi = st.selectbox(
            "Measure", list(options), format_func=lambda k: options[k].label, width=220,
            key="sales-kpi", persist_state="session",
        )  # fmt: skip
        step = "month"
        if selection.dates:
            steps = list(GRAIN_LABELS)
            default = steps.index(periods.choose_step(*selection.dates))
            step = st.selectbox(
                "Step", steps, default, format_func=GRAIN_LABELS.get, width=160,
                # Another period starts with the most readable step again.
                key=make_key(f"step-{selection.dates}"), persist_state="session",
            )  # fmt: skip
    return kpi, step


def show_breakdown(selection: Selection, kpi: kpis.KpiKey, display) -> None:
    """Show markets first; after a click, the products of that market."""
    roles = selection.roles
    columns = [c for c in dict.fromkeys((roles.country, roles.category, roles.product)) if c]
    if not columns:
        st.info("Choose a country, category or product column under **Columns**.")
        return
    column = st.segmented_control(
        "Split by", columns, default=get_next_column(selection), required=True,
        # The next step of the path becomes the new start.
        key=make_key(f"split-{get_path(selection)}"),
    )  # fmt: skip
    st.subheader(f"{display.label} by {escape(column)}")
    show_bars(selection, kpi, column, display, "sales-bars")


def show_details(selection: Selection, step: kpis.Grain) -> None:
    roles = selection.roles
    views = {"Periods": "periods"} if selection.dates else {}
    views |= {c: c for c in dict.fromkeys((roles.country, roles.category, roles.product)) if c}
    views["Order lines"] = "lines"
    path = get_path(selection)
    is_one_day = bool(selection.dates) and selection.dates[0] == selection.dates[1]
    is_at_end = is_one_day or (roles.product and roles.product in dict(path))
    st.subheader("Details")
    view = st.segmented_control(
        "Table", list(views), default="Order lines" if is_at_end else next(iter(views)),
        required=True, key=make_key(f"details-{path}-{is_one_day}"),
    )  # fmt: skip
    if view == "Periods":
        show_period_table(selection, step)
    elif view == "Order lines":
        show_order_lines(selection)
    else:
        show_group_table(selection, view, "sales")
