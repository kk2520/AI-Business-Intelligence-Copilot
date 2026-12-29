"""The Business analytics page: sales, products, finance and findings."""

import plotly.express as px
import streamlit as st

from dashboard import kpi_view
from dashboard.chart_style import CHART_COLOR, PERCENT_FORMAT, SECOND_COLOR, style_chart
from dashboard.kpi_view import GRAIN_LABELS, escape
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
from src import business, insights, kpis

ITEM_ROLES = {"product": "Product", "category": "Category", "country": "Country or market"}
KIND_LABELS = {"risk": "Risk", "opportunity": "Opportunity", "fact": "Fact"}


def choose_business(source: Source) -> Selection | None:
    selection = choose_selection(source)
    if selection is not None and "amount" not in selection.data:
        st.info(
            "Sales analysis needs a revenue column, or both a quantity and a unit "
            "price column. Choose them under **Columns** above."
        )
        return None
    return selection


@st.fragment
def show_overview_page(source: Source) -> None:
    st.title("Overview")
    if (selection := choose_business(source)) is not None:
        show_findings(selection)


@st.fragment
def show_sales_page(source: Source) -> None:
    st.title("Sales")
    if (selection := choose_business(source)) is not None:
        show_sales(selection)


@st.fragment
def show_products_page(source: Source) -> None:
    st.title("Products")
    if (selection := choose_business(source)) is not None:
        show_products(selection)


@st.fragment
def show_finance_page(source: Source) -> None:
    st.title("Finance")
    if (selection := choose_business(source)) is not None:
        show_finance(selection)


def get_values(selection: Selection, kpi: kpis.KpiKey) -> tuple[float | None, float | None]:
    now = business.calculate(selection.selected, selection.roles, kpi)
    before = None
    if selection.earlier is not None:
        before = business.calculate(selection.earlier, selection.roles, kpi)
    return now, before


def show_comparison_note(selection: Selection) -> None:
    if selection.earlier is not None:
        dates = kpi_view.format_range(*selection.earlier_dates)
        st.caption(f"Changes are compared with {dates}.")
    elif selection.period:
        st.caption("Choose a period in the filters to see changes over time.")


# --------------------------------------------------------------------------
# Sales
# --------------------------------------------------------------------------


def show_sales(selection: Selection) -> None:
    currency = selection.currency
    show_comparison_note(selection)
    returns = business.summarise_returns(selection.selected)
    show_metrics(
        [
            (money(currency, "Net revenue"), *get_values(selection, "revenue"),
             "Sum of all amounts. Returns reduce it."),
            (money(currency, "Gross revenue"), *get_values(selection, "gross_revenue"),
             "Sum of the positive amounts, before returns."),
            (money(currency, "Returned value"), *get_values(selection, "returns_value"),
             "Sum of the negative amounts."),
            (percent("Share returned"), returns.value_rate, None,
             "Returned value divided by gross revenue."),
            (number("Orders"), *get_values(selection, "orders"),
             "Orders with a negative total are not counted."),
            (number("Returned orders"), returns.returned_orders, None,
             "Orders with a negative total."),
            (money(currency, "Average order value"),
             *get_values(selection, "average_order_value"),
             "Revenue divided by orders that have an amount."),
            (number("Units sold"), *get_values(selection, "units_sold"),
             "Sum of the quantities. Returns reduce it."),
        ]
    )  # fmt: skip
    show_drivers(selection)

    options = {
        "revenue": money(currency, "Net revenue"),
        "gross_revenue": money(currency, "Gross revenue"),
        "returns_value": money(currency, "Returned value"),
        "orders": number("Orders"),
        "average_order_value": money(currency, "Average order value"),
        "units_sold": number("Units sold"),
    }
    options = {
        kpi: display for kpi, display in options.items()
        if get_values(selection, kpi)[0] is not None
    }  # fmt: skip
    left, right, _ = st.columns(3)
    kpi = left.selectbox(
        "Measure", list(options), format_func=lambda k: options[k].label, key="sales-kpi"
    )
    if selection.dates:
        grains = list(GRAIN_LABELS)
        grain = right.selectbox(
            "Step", grains, index=1, format_func=GRAIN_LABELS.get, key="sales-grain"
        )
        kpi_view.show_trend(
            selection.selected, kpi, grain, *selection.dates, options[kpi], "sum",
            key="sales-trend",
        )  # fmt: skip
    roles = {role: getattr(selection.roles, role) for role in ("country", "category")}
    for role, column in roles.items():
        if column:
            kpi_view.show_breakdown(
                selection.selected, kpi, selection.source.data[column], options[kpi],
                "sum", key=f"sales-by-{role}",
            )  # fmt: skip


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


# --------------------------------------------------------------------------
# Products
# --------------------------------------------------------------------------


def show_products(selection: Selection) -> None:
    roles = {
        role: getattr(selection.roles, role) for role in ITEM_ROLES
        if getattr(selection.roles, role)
    }  # fmt: skip
    if not roles:
        st.info("Choose a product, category or country column under **Columns**.")
        return
    role = st.segmented_control(
        "Analyse by", list(roles), format_func=ITEM_ROLES.get, default=next(iter(roles)),
        required=True, key="product-role",
    )  # fmt: skip
    labels = selection.source.data[roles[role]]
    table = business.rank_items(selection.selected, labels)
    spread = business.measure_concentration(table["revenue"])
    if spread is None:
        st.info("No item has positive revenue in this selection.")
        return
    show_metrics(
        [
            (number("Items with revenue"), spread.items, None, ""),
            (number("Items that bring 80%"), spread.items_for_80_percent, None,
             "The fewest items that together reach 80% of revenue (class A)."),
            (percent("Share of the top 10"), spread.top_10_share, None, ""),
            (number("Concentration (HHI)"), spread.hhi, None,
             "Sum of squared percentage shares: near 0 is spread out, 10,000 is one "
             "item. Above 2,500 is usually called highly concentrated."),
        ]
    )  # fmt: skip
    show_pareto(table, spread)

    names = {
        "item": ITEM_ROLES[role], "revenue": "Revenue", "share": "Share",
        "cumulative_share": "Cumulative share", "abc_class": "Class", "units": "Units",
        "orders": "Orders", "returns_value": "Returned value",
        "return_rate": "Share returned",
    }  # fmt: skip
    shares = ("share", "cumulative_share", "return_rate")
    st.subheader("Best and weakest")
    order = st.segmented_control(
        "Order", ["Highest revenue", "Lowest revenue", "Most returned"],
        default="Highest revenue", required=True, key="product-order",
    )  # fmt: skip
    if order == "Lowest revenue":
        table = table.sort_values("revenue", kind="stable")
    elif order == "Most returned":
        table = table.sort_values("returns_value", kind="stable")
    show_table(table, names, "items.csv", shares)

    st.subheader("Growth and decline")
    if selection.earlier is None:
        st.info("Choose a period in the filters to compare it with an earlier one.")
        return
    show_comparison_note(selection)
    changes = business.compare_items(selection.selected, selection.earlier, labels)
    show_change_chart(changes, selection.currency)
    changes["change_percent"] = changes["change_percent"] / 100
    show_table(
        changes,
        {"item": ITEM_ROLES[role], "current": "This period", "previous": "Earlier",
         "change": "Change", "change_percent": "Change %"},
        "item_changes.csv",
        ("change_percent",),
    )  # fmt: skip


def show_pareto(table, spread: business.Concentration) -> None:
    """Show the cumulative share, which reads the 80/20 rule off one axis."""
    ranked = table[table["revenue"] > 0].reset_index(drop=True)
    ranked["rank"] = ranked.index + 1
    st.write("**Cumulative share of revenue, from the strongest item to the weakest**")
    chart = px.line(
        ranked, x="rank", y="cumulative_share", custom_data=["item"],
        labels={"rank": "Number of items", "cumulative_share": "Share of revenue"},
        color_discrete_sequence=[CHART_COLOR],
    )  # fmt: skip
    chart.update_traces(
        line_width=2, mode="lines+markers" if len(ranked) <= 40 else "lines",
        hovertemplate="%{customdata[0]}<br>Top %{x}: %{y:.1%}<extra></extra>",
    )  # fmt: skip
    chart.add_hline(y=business.PARETO_SHARE, line_dash="dot", line_color="gray",
                    annotation_text="80%")  # fmt: skip
    chart.update_yaxes(tickformat=PERCENT_FORMAT, range=[0, 1.05])
    chart.update_layout(height=320)
    st.plotly_chart(style_chart(chart), width="stretch", key="pareto-chart")
    st.caption(
        f"{spread.items_for_80_percent:,} of {spread.items:,} items "
        f"({spread.items_for_80_percent / spread.items:.0%}) bring in 80% of revenue. "
        "Items with zero or negative revenue are not part of this chart."
    )


def show_change_chart(changes, currency: str | None) -> None:
    """Show the largest gains and losses."""
    moved = changes[changes["change"] != 0]
    if moved.empty:
        st.write("Nothing changed.")
        return
    gains, losses = moved[moved["change"] > 0], moved[moved["change"] < 0]
    shown = [*gains.head(5).index, *losses.tail(5).index]
    top = moved.loc[shown]
    direction = ["Growth" if value > 0 else "Decline" for value in top["change"]]
    chart = px.bar(
        top, x="change", y="item", orientation="h", color=direction,
        color_discrete_map={"Growth": CHART_COLOR, "Decline": SECOND_COLOR},
        labels={"change": f"Change in revenue{f' ({currency})' if currency else ''}",
                "item": "", "color": ""},
    )  # fmt: skip
    chart.update_traces(hovertemplate="%{y}<br>%{x:,.2f}<extra></extra>")
    chart.update_yaxes(type="category", categoryorder="array",
                       categoryarray=top["item"].tolist()[::-1])  # fmt: skip
    st.caption("Up to five items with the largest growth and the largest decline.")
    st.plotly_chart(style_chart(chart), width="stretch", key="change-chart")


# --------------------------------------------------------------------------
# Finance
# --------------------------------------------------------------------------


def show_finance(selection: Selection) -> None:
    currency = selection.currency
    show_comparison_note(selection)
    show_metrics(
        [
            (money(currency, "Net revenue"), *get_values(selection, "revenue"), ""),
            (money(currency, "Cost"), *get_values(selection, "cost"),
             "Sum of the line costs, or of quantity × unit cost."),
            (money(currency, "Gross profit"), *get_values(selection, "gross_profit"),
             "Revenue minus cost, only over rows that have both."),
            (percent("Gross margin"), *get_values(selection, "gross_margin"),
             "Gross profit divided by the revenue of the same rows."),
        ]
    )  # fmt: skip
    budget, _ = get_values(selection, "budget")
    revenue, _ = get_values(selection, "revenue")
    if budget is not None and revenue is not None:
        gap = kpis.compare(revenue, budget)
        display = money(currency)
        st.info(
            f"**Budget versus actual:** revenue is {kpi_view.format_value(revenue, display)}"
            f" against a budget of {kpi_view.format_value(budget, display)}: "
            f"{kpi_view.format_change(gap, display)}."
        )
    available = {
        "gross_profit": money(currency, "Gross profit"),
        "gross_margin": percent("Gross margin"),
        "cost": money(currency, "Cost"),
        "revenue": money(currency, "Net revenue"),
    }
    available = {
        kpi: display for kpi, display in available.items()
        if get_values(selection, kpi)[0] is not None
    }  # fmt: skip
    if available:
        kpi = st.selectbox(
            "Financial measure", list(available),
            format_func=lambda k: available[k].label, key="finance-kpi",
        )  # fmt: skip
        if selection.dates:
            days = (selection.dates[1] - selection.dates[0]).days
            kpi_view.show_trend(
                selection.selected, kpi, "month" if days > 62 else "day",
                *selection.dates, available[kpi], "sum", key="finance-trend",
            )  # fmt: skip
        column = selection.roles.category or selection.roles.product
        if column:
            kpi_view.show_breakdown(
                selection.selected, kpi, selection.source.data[column], available[kpi],
                "sum", key="finance-breakdown",
            )  # fmt: skip

    st.subheader("What can be calculated")
    st.caption("Missing figures are never estimated or filled in.")
    icons = {"actual": "Actual", "estimated": "Estimate", "unavailable": "Not available"}
    for line in business.list_metric_status(selection.selected, selection.roles):
        st.markdown(f"- **{line.name}** ({icons[line.status]}): {escape(line.detail)}")


# --------------------------------------------------------------------------
# Findings
# --------------------------------------------------------------------------


def show_findings(selection: Selection) -> None:
    st.caption(
        "These findings follow fixed rules and use calculated figures only. "
        "Suggestions are ideas to check, not facts."
    )
    show_comparison_note(selection)
    found = insights.find_insights(
        selection.source.data, selection.selected, selection.roles, selection.currency,
        selection.earlier,
    )  # fmt: skip
    if not found:
        st.write("No findings for this selection.")
    for insight in found:
        with st.container(border=True):
            st.markdown(f"**{KIND_LABELS[insight.kind]}: {escape(insight.title)}**")
            st.write(escape(insight.text))
            if insight.action:
                st.markdown(f"*Suggestion:* {escape(insight.action)}")
            st.caption(f"How it was calculated: {escape(insight.calculation)}")
