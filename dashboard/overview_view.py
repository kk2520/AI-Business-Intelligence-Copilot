"""The Overview page: the whole business on one screen."""

from dataclasses import replace

import streamlit as st

from dashboard.cards import Card, make_card, show_cards
from dashboard.charts import show_bar_card, show_trend
from dashboard.forecast_view import show_forecast_chart
from dashboard.kpi_view import escape, format_value
from dashboard.navigation import go_to
from dashboard.page_parts import open_page, show_group_table, show_path
from dashboard.selection import Selection, Source, money, number, percent, remember
from src import business, forecasting, insights
from src.forecasting import ForecastError

KIND_LABELS = {"risk": "Risk", "opportunity": "Opportunity", "fact": "Fact"}
KIND_COLORS = {"risk": "red", "opportunity": "green", "fact": "blue"}
FINDINGS_SHOWN = 3
MONTHS_AHEAD = 3
QUESTIONS = [
    "What was our total revenue last year?",
    "What are the top three business risks in this dataset?",
    "What should the business focus on next month?",
]


@st.fragment
def show_overview_page(source: Source) -> None:
    sections = ("kpis", "sales", "products", "markets", "findings")
    selection = open_page("Overview", source, QUESTIONS, sections)
    if selection is None:
        return
    show_kpis(selection)
    show_path(selection)
    revenue = money(selection.currency, "Revenue")
    roles = selection.roles
    column = roles.product or roles.category or roles.country
    with st.container(key="wrap_main"):
        left, right = st.columns([3, 2] if column else [1, 0.01])
        with left.container(key="card_trend", height="stretch"):
            st.subheader("Revenue trend")
            show_trend(selection, "revenue", revenue, "overview-trend", height=330)
        if column:
            with right:
                show_bar_card(selection, "revenue", column, revenue, "overview_bars", limit=8)
    with st.container(key="wrap_more"):
        left, right = st.columns([3, 2])
        with left.container(key="card_findings", height="stretch"):
            show_findings(selection)
        with right.container(key="card_forecast", height="stretch"):
            show_short_forecast(selection)
    if table_column := roles.country or roles.category:
        with st.container(key="card_table"):
            st.subheader(f"Revenue by {escape(table_column)}")
            show_group_table(selection, table_column, "overview")


def show_kpis(selection: Selection) -> None:
    show_cards(selection, remember(selection, "overview", lambda: make_cards(selection)), "overview")


def make_cards(selection: Selection) -> list[Card]:
    currency = selection.currency
    cards = [
        make_card(selection, "revenue", money(currency, "Revenue")),
        make_card(selection, "orders", number("Orders")),
        make_card(selection, "average_order_value", money(currency, "Average order value")),
        make_card(selection, "customers", number("Customers")),
    ]
    margin = make_card(selection, "gross_margin", percent("Gross margin"))
    if margin.value is None:  # Without costs, units say more than an empty card.
        margin = make_card(selection, "units_sold", number("Units sold"))
    return [*cards, margin]


def show_findings(selection: Selection) -> None:
    """Show the three most important findings; the others are one click away."""
    st.subheader("Findings")
    found = remember(selection, "findings", lambda: insights.find_insights(
        selection.source.data, selection.selected, selection.roles, selection.currency,
        selection.earlier,
    ))  # fmt: skip
    if not found:
        st.write("No findings for this selection.")
        return
    for insight in found[:FINDINGS_SHOWN]:
        show_finding(insight)
    if found[FINDINGS_SHOWN:]:
        with st.expander(f"{len(found) - FINDINGS_SHOWN} more findings"):
            for insight in found[FINDINGS_SHOWN:]:
                show_finding(insight)
    st.caption("Findings follow fixed rules and use calculated figures only. Suggestions are "
               "ideas to check, not facts.")  # fmt: skip


def show_finding(insight: insights.Insight) -> None:
    kind = f":{KIND_COLORS[insight.kind]}-badge[{KIND_LABELS[insight.kind]}]"
    st.markdown(f"{kind} **{escape(insight.title)}**",
                help=f"How it was calculated: {escape(insight.calculation)}")  # fmt: skip
    text = escape(insight.text)
    if insight.action:
        text += f" *Suggestion:* {escape(insight.action)}"
    st.caption(text)


def show_short_forecast(selection: Selection) -> None:
    """Estimate the next months from all history up to the end of the period."""
    st.subheader("Next 3 months (estimate)")
    if not selection.dates or business.calculate(
        selection.undated, selection.roles, "revenue"
    ) is None:  # fmt: skip
        st.info("A forecast needs dates and revenue.")
        return
    first, end = selection.period.first, selection.dates[1]
    history, _ = forecasting.get_history(selection.undated, "revenue", "month", first, end)
    try:
        forecast = forecasting.make_forecast(history, "month", MONTHS_AHEAD)
    except ForecastError as error:
        st.info(str(error))
    else:
        display = money(selection.currency, "Revenue")
        total = forecast.future["forecast"].sum()
        whole = replace(display, decimals=0)
        st.markdown(f"**{escape(format_value(total, whole))}** in total")
        show_forecast_chart(forecast, display, key="overview-forecast", height=250)
        st.caption("It continues patterns of the past and is not a promise.")
    if st.button("Open Forecasting", type="tertiary", icon=":material/arrow_forward:"):
        go_to("Forecasting")
