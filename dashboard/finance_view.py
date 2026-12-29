"""The Finance page: from revenue to profit, and what cannot be calculated."""

import plotly.graph_objects as go
import streamlit as st

from dashboard import kpi_view
from dashboard.cards import make_card, show_cards
from dashboard.chart_style import CHART_COLOR, EARLIER_COLOR, style_chart
from dashboard.charts import show_bars, show_trend
from dashboard.kpi_view import escape
from dashboard.page_parts import open_page, show_path
from dashboard.selection import Selection, Source, money, percent, remember, show_table
from src import business, kpis

QUESTIONS = [
    "What are the top three business risks in this dataset?",
    "What revenue can we expect in the next 3 months?",
]
STATUS_LABELS = {"actual": "Actual", "estimated": "Estimate", "unavailable": "Not available"}


@st.fragment
def show_finance_page(source: Source) -> None:
    selection = open_page("Finance", source, QUESTIONS, ("kpis", "finance"))
    if selection is None:
        return
    currency = selection.currency
    show_cards(selection, remember(selection, "finance", lambda: [
        make_card(selection, "revenue", money(currency, "Net revenue")),
        make_card(selection, "cost", money(currency, "Cost"), "neutral"),
        make_card(selection, "gross_profit", money(currency, "Gross profit")),
        make_card(selection, "gross_margin", percent("Gross margin")),
    ]), "finance")  # fmt: skip
    show_budget(selection)
    show_path(selection)
    with st.container(key="wrap_main"):
        left, right = st.columns(2)
        with left.container(key="card_steps", height="stretch"):
            show_profit_steps(selection)
        with right.container(key="card_trend", height="stretch"):
            kpi, display = choose_measure(selection)
            show_trend(selection, kpi, display, "finance-trend", height=290)
    column = selection.roles.category or selection.roles.product
    if column:
        with st.container(key="wrap_more"):
            left, right = st.columns(2)
            with left.container(key="card_breakdown", height="stretch"):
                st.subheader(f"{display.label} by {escape(column)}")
                show_bars(selection, kpi, column, display, "finance-bars")
            with right.container(key="card_table", height="stretch"):
                show_profit_table(selection, column)
    with st.container(key="card_status"):
        show_status(selection)


def show_budget(selection: Selection) -> None:
    rows, roles = selection.selected, selection.roles
    budget = business.calculate(rows, roles, "budget")
    revenue = business.calculate(rows, roles, "revenue")
    if budget is None or revenue is None:
        return
    display = money(selection.currency)
    st.info(
        f"**Budget versus actual:** revenue is {kpi_view.format_value(revenue, display)}"
        f" against a budget of {kpi_view.format_value(budget, display)}: "
        f"{kpi_view.format_change(kpis.compare(revenue, budget), display)}."
    )


def show_profit_steps(selection: Selection) -> None:
    """Show how gross revenue becomes gross profit."""
    steps = business.explain_profit(selection.selected, selection.roles)
    if not steps:
        st.info("The selected rows have no revenue.")
        return
    display = money(selection.currency)
    st.subheader(f"From revenue to {'profit' if len(steps) > 3 else 'net revenue'}")
    chart = go.Figure(go.Waterfall(
        x=[step.name for step in steps], y=[step.value for step in steps],
        measure=["absolute" if step.is_total else "relative" for step in steps],
        text=[kpi_view.shorten_value(round(step.value), money(None)).removesuffix(".00")
              for step in steps],
        textposition="outside", cliponaxis=False,
        customdata=[kpi_view.format_value(step.value, display) for step in steps],
        hovertemplate="%{x}<br>%{customdata}<extra></extra>",
        totals_marker_color=CHART_COLOR, decreasing_marker_color=EARLIER_COLOR,
        increasing_marker_color=EARLIER_COLOR,
        connector={"line": {"color": "#c9d3e0", "width": 1}},
    ))  # fmt: skip
    top = max(step.value for step in steps)
    chart.update_yaxes(title=kpi_view.axis_title(display), range=[0, 1.12 * top] if top > 0 else None)
    st.plotly_chart(style_chart(chart, 330), width="stretch", key="finance-steps",
                    config={"displayModeBar": False}, alt="Steps from revenue to profit")  # fmt: skip
    st.caption("Blue bars are totals, grey bars are deductions.")


def choose_measure(selection: Selection):
    """Let the user choose the measure of the trend and the category chart."""
    currency = selection.currency
    options = {
        "gross_margin": percent("Gross margin"),
        "gross_profit": money(currency, "Gross profit"),
        "cost": money(currency, "Cost"),
        "revenue": money(currency, "Net revenue"),
    }
    options = {
        kpi: display for kpi, display in options.items()
        if business.calculate(selection.selected, selection.roles, kpi) is not None
    } or {"revenue": money(currency, "Net revenue")}  # fmt: skip
    kpi = st.selectbox(
        "Financial measure", list(options), format_func=lambda k: options[k].label,
        key="finance-kpi", persist_state="session",
    )  # fmt: skip
    st.subheader(f"{options[kpi].label} over time")
    return kpi, options[kpi]


def show_profit_table(selection: Selection, column: str) -> None:
    """Show all financial figures of every category."""
    st.subheader(f"Figures by {escape(column)}")
    names = {"revenue": "Net revenue", "cost": "Cost", "gross_profit": "Gross profit",
             "gross_margin": "Gross margin"}  # fmt: skip
    labels = selection.source.data[column]
    table = None
    for kpi in names:
        if business.calculate(selection.selected, selection.roles, kpi) is None:
            continue
        values = kpis.calculate_breakdown(selection.selected, kpi, labels)
        values = values.rename(columns={"value": kpi})
        table = values if table is None else table.merge(values, on="category", how="left")
    if table is not None:
        show_table(table, {"category": column} | names, "finance.csv", ("gross_margin",))


def show_status(selection: Selection) -> None:
    st.subheader("What can be calculated")
    st.caption("Missing figures are never estimated or filled in.")
    for line in business.list_metric_status(selection.selected, selection.roles):
        st.markdown(f"- **{line.name}** ({STATUS_LABELS[line.status]}): {escape(line.detail)}")
