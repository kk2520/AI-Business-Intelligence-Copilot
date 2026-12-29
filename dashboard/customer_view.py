"""The Customer analytics page: segments, retention, churn risk and value."""

import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from dashboard.chart_style import BLUE_SCALE, CHART_COLOR, SECOND_COLOR, style_chart
from dashboard.selection import (
    Selection,
    Source,
    choose_selection,
    money,
    number,
    percent,
    show_metrics,
    show_table,
)
from src import business, customers

TABLE_NAMES = {
    "customer": "Customer", "segment": "Segment", "orders": "Orders",
    "revenue": "Revenue", "average_order_value": "Average order value",
    "units": "Units", "first_purchase": "First purchase",
    "last_purchase": "Last purchase", "days_since_last": "Days since last",
    "r": "R", "f": "F", "m": "M",
}  # fmt: skip


@st.fragment
def show_customers(source: Source) -> None:
    """Show the page. Only the open tab is calculated."""
    selection = choose_selection(source)
    if selection is None:
        return
    if "customer" not in selection.data:
        st.info("Customer analysis needs a customer column. Choose it under **Columns used**.")
        return
    if selection.selected["customer"].notna().sum() == 0:
        st.info("The selected rows have no customer IDs.")
        return
    overview, segments, retention, churn = st.tabs(
        ["Overview", "Segments (RFM)", "Retention", "Churn and value"],
        key="customer_tab", on_change="rerun",
    )  # fmt: skip
    table = customers.build_customer_table(
        selection.selected, source.data[selection.roles.customer]
    )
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


def show_overview(selection: Selection, table) -> None:
    buyers = table[table["orders"] > 0] if "orders" in table else table
    returning = float((buyers["orders"] > 1).mean()) if len(buyers) else None
    metrics = [(number("Customers"), len(table), None, "Distinct customer IDs.")]
    if "orders" in table:
        metrics += [
            (percent("Bought more than once"), returning, None,
             "Customers with at least two orders in this selection."),
            (number("Orders per customer", 2), table["orders"].mean(), None, ""),
        ]  # fmt: skip
    if "revenue" in table:
        metrics.append(
            (money(selection.currency, "Revenue per customer"), table["revenue"].mean(),
             None, "Revenue with a known customer divided by customers.")
        )  # fmt: skip
    show_metrics(metrics)
    coverage = customers.get_customer_coverage(selection.selected)
    if coverage.rows_with_customer < coverage.rows:
        text = (
            f"{coverage.rows - coverage.rows_with_customer:,} of {coverage.rows:,} rows "
            "have no customer and are not part of this page."
        )
        if coverage.revenue_share is not None:
            text += f" The page covers {coverage.revenue_share:.1%} of gross revenue."
        st.caption(text)
    if "revenue" in table:
        spread = business.measure_concentration(table["revenue"])
        if spread:
            st.write(
                f"The 10 largest customers bring in **{spread.top_10_share:.1%}** of this "
                f"revenue, and {spread.items_for_80_percent:,} of {spread.items:,} "
                "customers bring in 80%."
            )
    st.subheader("Highest-value customers")
    show_table(table, TABLE_NAMES, "customers.csv")


def show_segments(selection: Selection, table) -> None:
    scored = customers.score_rfm(table)
    if scored.empty:
        st.info(
            "RFM needs a date column, a revenue column and at least "
            f"{customers.MIN_CUSTOMERS_FOR_RFM} customers with a purchase."
        )
        return
    st.caption(
        "Each customer gets 1 to 5 points for how recently they bought (R), how often "
        "(F) and how much they spent (M), compared with the other customers here. Days "
        "count back from the newest date in the data."
    )
    summary = customers.summarise_segments(scored)
    chart = px.bar(
        summary, x="customers", y="segment", orientation="h", text="customers",
        labels={"customers": "Customers", "segment": ""},
        color_discrete_sequence=[CHART_COLOR],
    )  # fmt: skip
    chart.update_yaxes(autorange="reversed")
    chart.update_traces(texttemplate="%{x:,}", hovertemplate="%{y}: %{x:,}<extra></extra>")
    chart.update_layout(height=300)
    st.plotly_chart(style_chart(chart), width="stretch", key="segment-chart")
    summary["meaning"] = summary["segment"].map(customers.SEGMENTS)
    show_table(
        summary,
        {"segment": "Segment", "meaning": "Meaning", "customers": "Customers",
         "customer_share": "Share of customers", "revenue": "Revenue",
         "revenue_share": "Share of revenue", "average_orders": "Average orders",
         "average_days_since_last": "Average days since last"},
        "segments.csv", ("customer_share", "revenue_share"),
    )  # fmt: skip
    segment = st.selectbox("Show the customers of", summary["segment"], key="segment")
    show_table(scored[scored["segment"] == segment], TABLE_NAMES, "segment_customers.csv")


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
    st.write("**New and returning customers per month**")
    chart = go.Figure()
    for column, name, color in (
        ("returning", "Returning", CHART_COLOR), ("new", "New", SECOND_COLOR),
    ):  # fmt: skip
        chart.add_bar(x=activity["period"], y=activity[column], name=name,
                      marker_color=color,
                      hovertemplate="%{x|%b %Y}: %{y:,}<extra>" + name + "</extra>")  # fmt: skip
    chart.update_layout(barmode="stack", height=320, yaxis_title="Customers",
                        legend={"orientation": "h", "y": 1.12})  # fmt: skip
    st.plotly_chart(style_chart(chart), width="stretch", key="new-returning-chart")
    st.caption(
        "In the first month everyone counts as new, because earlier purchases are not "
        "in the data."
    )
    monthly = customers.calculate_retention(data)
    if not monthly.empty:
        average = monthly["retained"].sum() / monthly["customers"].sum()
        st.write(
            f"On average, **{average:.1%}** of the customers of one month bought again in "
            "the next month."
        )
    st.write("**Cohorts: share of customers who bought again, by month of first purchase**")
    cohorts = customers.build_cohorts(data)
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
    heat.update_layout(height=max(300, 26 * len(cohorts) + 90))
    st.plotly_chart(style_chart(heat), width="stretch", key="cohort-chart")
    st.caption("The number of new customers is in brackets. Empty cells are not complete yet.")
    with st.expander("Cohort table"):
        named = cohorts.reset_index().rename(columns=str)
        names = {"cohort": "First month", "customers": "Customers"}
        names |= {str(age): f"Month {age}" for age in ages}
        show_table(named, names, "cohorts.csv", tuple(str(age) for age in ages))


def show_churn(selection: Selection, table) -> None:
    if "days_since_last" not in table:
        st.info("Churn indicators need a date column.")
        return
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
    show_table(inactive, TABLE_NAMES, "inactive_customers.csv")

    st.subheader("Customer value (estimate)")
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
