"""The Customers page: segments, retention, churn risk and value."""

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from dashboard.cards import Card, make_card, show_cards
from dashboard.chart_style import BLUE_SCALE, CHART_COLOR, TEAL, style_chart
from dashboard.charts import get_chart_key, read_click, show_simple_bars
from dashboard.page_parts import make_file_name, open_page
from dashboard.selection import (
    Selection, Source, money, number, percent, remember, show_metrics, show_table,
)  # fmt: skip
from src import business, customers

TABLE_NAMES = {
    "customer": "Customer", "segment": "Segment", "orders": "Orders",
    "revenue": "Revenue", "average_order_value": "Average order value",
    "units": "Units", "first_purchase": "First purchase",
    "last_purchase": "Last purchase", "days_since_last": "Days since last",
    "r": "R", "f": "F", "m": "M",
}  # fmt: skip
SEGMENT_TAB = "Segments (RFM)"
TOP_CUSTOMERS = 10
QUESTIONS = [
    "Which customer segments do we have?",
    "Who are our top 10 customers by revenue?",
    "How many customers do we have?",
]


@st.fragment
def show_customers(source: Source) -> None:
    """Show the page. Only the open tab is calculated."""
    selection = open_page(
        "Customers", source, QUESTIONS, ("kpis", "customers"), needs_revenue=False
    )
    if selection is None:
        return
    if "customer" not in selection.data:
        st.info("Customer analysis needs a customer column. Choose it under **Columns**.")
        return
    if selection.selected["customer"].notna().sum() == 0:
        st.info("The selected rows have no customer IDs.")
        return
    labels = source.data[selection.roles.customer]
    table = remember(selection, "customers", lambda: customers.build_customer_table(
        selection.selected, labels
    ))  # fmt: skip
    cards = remember(selection, "customer-cards", lambda: make_cards(selection, table))
    show_cards(selection, cards, "customers")
    show_coverage(selection)
    overview, segments, retention, churn = st.tabs(
        ["Overview", SEGMENT_TAB, "Retention", "Churn and value"],
        key="customer_tab", on_change="rerun",
    )  # fmt: skip
    if overview.open:
        with overview:
            show_overview(selection, table)
    if segments.open:
        with segments:
            show_segments(selection, table)
    if retention.open:
        with retention:
            show_retention(selection)
    if churn.open:
        with churn:
            show_churn(selection, table)


def make_cards(selection: Selection, table: pd.DataFrame) -> list[Card]:
    """Build the cards; averages have no small chart, because one month is too short."""
    now, before = customers.summarise_customers(table), None
    if selection.earlier is not None and selection.earlier["customer"].notna().any():
        labels = selection.source.data[selection.roles.customer]
        before = customers.summarise_customers(
            customers.build_customer_table(selection.earlier, labels)
        )
    cards = [make_card(selection, "customers", number("Customers"))]
    for display, name, formula in (
        (percent("Bought more than once"), "returning_share",
         "Customers with at least two orders ÷ customers with an order"),
        (number("Orders per customer", 2), "orders_per_customer", "Average over all customers"),
        (money(selection.currency, "Revenue per customer"), "revenue_per_customer",
         "Revenue with a known customer ÷ customers"),
    ):  # fmt: skip
        value = getattr(now, name)
        if value is not None:
            earlier = None if before is None else getattr(before, name)
            cards.append(Card(display, value, earlier, formula, source=selection.roles.customer))
    return cards


def show_coverage(selection: Selection) -> None:
    """Say which part of the data has no customer."""
    coverage = customers.get_customer_coverage(selection.selected)
    if coverage.rows_with_customer == coverage.rows:
        return
    text = (
        f"{coverage.rows - coverage.rows_with_customer:,} of {coverage.rows:,} rows "
        "have no customer and are not part of this page."
    )
    if coverage.revenue_share is not None:
        text += f" The page covers {coverage.revenue_share:.1%} of gross revenue."
    st.caption(text)


# --------------------------------------------------------------------------
# Overview
# --------------------------------------------------------------------------


def show_overview(selection: Selection, table: pd.DataFrame) -> None:
    scored = customers.score_rfm(table)
    has_revenue = "revenue" in table
    if has_revenue:
        with st.container(key="wrap_customers"):
            left, right = st.columns(2)
            with left.container(key="card_segments", height="stretch"):
                st.subheader("Customers by segment")
                if scored.empty:
                    explain_missing_segments()
                else:
                    show_segment_bars(scored)
                    st.caption("Click a segment to see its customers.")
            with right.container(key="card_top_customers", height="stretch"):
                st.subheader("Customers with the highest revenue")
                top = table.head(TOP_CUSTOMERS).set_index("customer")["revenue"]
                show_simple_bars(top, money(selection.currency), "top-customers",
                                 "Revenue of the largest customers")  # fmt: skip
                show_concentration(table)
    with st.container(key="card_customer_table"):
        st.subheader("All customers")
        show_table(table, TABLE_NAMES, make_file_name("customers", selection, ".csv"))


def show_concentration(table: pd.DataFrame) -> None:
    spread = business.measure_concentration(table["revenue"])
    if spread:
        st.caption(
            f"The 10 largest customers bring in {spread.top_10_share:.1%} of this "
            f"revenue, and {spread.items_for_80_percent:,} of {spread.items:,} "
            "customers bring in 80%."
        )


# --------------------------------------------------------------------------
# Segments
# --------------------------------------------------------------------------


def explain_missing_segments() -> None:
    st.info(
        "RFM needs a date column, a revenue column and at least "
        f"{customers.MIN_CUSTOMERS_FOR_RFM} customers with a purchase."
    )


def open_segment(key: str) -> None:
    """Show the customers of the clicked bar in the Segments tab."""
    point = read_click(key)
    if point is not None:
        st.session_state["segment"] = point["y"]
        st.session_state["customer_tab"] = SEGMENT_TAB


def show_segment_bars(scored: pd.DataFrame) -> None:
    counts = customers.summarise_segments(scored).set_index("segment")["customers"]
    key = get_chart_key("segments")
    show_simple_bars(counts, number("Customers"), key, "Number of customers per segment",
                     lambda: open_segment(key))  # fmt: skip


def show_segments(selection: Selection, table: pd.DataFrame) -> None:
    scored = customers.score_rfm(table)
    if scored.empty:
        explain_missing_segments()
        return
    summary = customers.summarise_segments(scored)
    summary["meaning"] = summary["segment"].map(customers.SEGMENTS)
    with st.container(key="wrap_segments"):
        left, right = st.columns([2, 3])
        with left.container(key="card_segment_bars", height="stretch"):
            st.subheader("Customers by segment")
            show_segment_bars(scored)
            st.caption(
                "Each customer gets 1 to 5 points for how recently they bought (R), how "
                "often (F) and how much they spent (M), compared with the other customers "
                "here. Days count back from the newest date in the selection."
            )
        with right.container(key="card_segment_table", height="stretch"):
            st.subheader("What the segments bring in")
            show_table(
                summary,
                {"segment": "Segment", "meaning": "Meaning", "customers": "Customers",
                 "customer_share": "Share of customers", "revenue": "Revenue",
                 "revenue_share": "Share of revenue", "average_orders": "Average orders",
                 "average_days_since_last": "Average days since last"},
                make_file_name("segments", selection, ".csv"), ("customer_share", "revenue_share"),
            )  # fmt: skip
    with st.container(key="card_segment_customers"):
        st.subheader("Customers of one segment")
        names = summary["segment"].tolist()
        if st.session_state.get("segment") not in names:
            st.session_state["segment"] = names[0]  # Another filter can empty a segment.
        segment = st.selectbox("Segment", names, key="segment")
        show_table(scored[scored["segment"] == segment], TABLE_NAMES,
                   make_file_name(f"customers_{segment}", selection, ".csv"))  # fmt: skip


# --------------------------------------------------------------------------
# Retention
# --------------------------------------------------------------------------


def show_retention(selection: Selection) -> None:
    if "date" not in selection.data:
        st.info("Retention needs a date column.")
        return
    # A date filter would make every customer look new, so it is not used here.
    data = selection.undated
    if selection.period and selection.period.chosen:
        st.caption("This tab uses all dates, because it needs the full customer history.")
    activity = customers.count_new_and_returning(data, "month")
    if activity.empty:
        st.info("No purchases with both a customer and a date were found.")
        return
    with st.container(key="card_new_returning"):
        st.subheader("New and returning customers per month")
        show_new_and_returning(activity)
        note = "In the first month everyone counts as new, because earlier purchases are not in the data."
        monthly = customers.calculate_retention(data)
        if not monthly.empty:
            average = monthly["retained"].sum() / monthly["customers"].sum()
            st.write(
                f"On average, **{average:.1%}** of the customers of one month bought again in "
                "the next month."
            )
        st.caption(note)
    with st.container(key="card_cohorts"):
        st.subheader("Customers who bought again, by month of first purchase")
        show_cohorts(customers.build_cohorts(data))


def show_new_and_returning(activity: pd.DataFrame) -> None:
    chart = go.Figure()
    for column, name, color in (
        ("returning", "Returning", CHART_COLOR), ("new", "New", TEAL),
    ):  # fmt: skip
        chart.add_bar(x=activity["period"], y=activity[column], name=name,
                      marker_color=color,
                      hovertemplate="%{x|%b %Y}: %{y:,}<extra>" + name + "</extra>")  # fmt: skip
    chart.update_layout(barmode="stack", yaxis_title="Customers",
                        legend={"orientation": "h", "y": 1.12})  # fmt: skip
    st.plotly_chart(style_chart(chart, 320), width="stretch", key="new-returning-chart",
                    alt="New and returning customers per month")  # fmt: skip


def show_cohorts(cohorts: pd.DataFrame) -> None:
    ages = [c for c in cohorts.columns if c != "customers"]
    if len(ages) < 2:
        st.info("Cohorts need at least two complete months.")
        return
    shares = cohorts[ages[1:]]
    heat = go.Figure(
        go.Heatmap(
            z=shares, x=[f"{age}" for age in ages[1:]],
            y=[f"{day:%b %Y} ({size:,})" for day, size in cohorts["customers"].items()],
            colorscale=BLUE_SCALE, colorbar={"tickformat": ".0%"}, xgap=2, ygap=2,
            hovertemplate="%{y}<br>%{x} months later: %{z:.1%}<extra></extra>",
        )
    )  # fmt: skip
    heat.update_yaxes(autorange="reversed", type="category")
    heat.update_xaxes(title="Months after the first purchase", type="category")
    st.plotly_chart(style_chart(heat, max(300, 26 * len(cohorts) + 90)), width="stretch",
                    key="cohort-chart", alt="Share of customers who bought again")  # fmt: skip
    st.caption("The number of new customers is in brackets. Empty cells are not complete yet.")
    with st.expander("Cohort table"):
        named = cohorts.reset_index().rename(columns=str)
        names = {"cohort": "First month", "customers": "Customers"}
        names |= {str(age): f"Month {age}" for age in ages}
        show_table(named, names, "cohorts.csv", tuple(str(age) for age in ages))


# --------------------------------------------------------------------------
# Churn and value
# --------------------------------------------------------------------------


def show_churn(selection: Selection, table: pd.DataFrame) -> None:
    if "days_since_last" not in table:
        st.info("Churn indicators need a date column.")
        return
    with st.container(key="card_inactive"):
        st.subheader("Inactive customers")
        show_inactive(selection, table)
    with st.container(key="card_value"):
        st.subheader("Customer value (estimate)")
        show_value(selection, table)


def show_inactive(selection: Selection, table: pd.DataFrame) -> None:
    suggested = customers.suggest_inactive_days(selection.undated)
    days = st.number_input(
        "Days without a purchase before a customer counts as inactive",
        min_value=1, max_value=1000, value=suggested,
        help="The suggestion comes from your data: 90% of repeat purchases happened "
        "within this time (at least 30 and at most 365 days).",
        key=f"inactive-days-{selection.source.version}",
    )  # fmt: skip
    buyers = table.dropna(subset=["days_since_last"])
    inactive = buyers[buyers["days_since_last"] > days]
    share = len(inactive) / len(buyers) if len(buyers) else None
    revenue = inactive["revenue"].sum() if "revenue" in inactive else None
    show_metrics(
        [
            (number("Inactive customers"), len(inactive), None, ""),
            (percent("Share inactive"), share, None, ""),
            (money(selection.currency, "Their past revenue"), revenue, None, ""),
        ],
        per_row=3,
    )
    st.caption(
        "This is an indicator, not proof: the data does not say whether a customer has "
        "really left."
    )
    show_table(inactive, TABLE_NAMES, make_file_name("inactive_customers", selection, ".csv"))


def show_value(selection: Selection, table: pd.DataFrame) -> None:
    years = st.slider("Assumed years as a customer", 0.5, 10.0, 2.0, 0.5, key="clv-years")
    margin = business.calculate(selection.selected, selection.roles, "gross_margin")
    value = customers.estimate_customer_value(table, selection.selected, years, margin)
    if value is None:
        st.info("The estimate needs revenue and at least 90 days of data.")
        return
    kind = "gross profit" if margin is not None else "revenue"
    show_metrics(
        [
            (money(selection.currency, "Revenue per customer and year"),
             value.yearly_revenue_per_customer, None,
             f"Based on {value.observed_days:,} days of data."),
            (money(selection.currency, f"Estimated lifetime {kind}"),
             value.lifetime_value, None, ""),
        ],
        per_row=2,
    )  # fmt: skip
    st.caption(
        f"**Estimate:** yearly revenue per customer × {years:g} assumed years"
        + (f" × {margin:.1%} gross margin" if margin is not None else "")
        + ". Your data cannot confirm how long customers stay."
    )
