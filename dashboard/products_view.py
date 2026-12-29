"""The Products page: strongest and weakest items, concentration, growth and returns."""

import pandas as pd
import plotly.express as px
import streamlit as st

from dashboard.cards import make_card, make_custom_card, show_cards
from dashboard.chart_style import CHART_COLOR, PERCENT_FORMAT, SECOND_COLOR, style_chart
from dashboard.charts import show_bar_card, show_trend
from dashboard.kpi_view import escape, format_range
from dashboard.page_parts import make_file_name, open_page, show_path
from dashboard.sales_view import get_return_rate
from dashboard.selection import Selection, Source, money, number, percent, remember, show_table
from src import business, kpis

ITEM_ROLES = {"product": "Product", "category": "Category", "country": "Country or market"}
QUESTIONS = [
    "Which products generated the most revenue?",
    "What should the business focus on next month?",
]


@st.fragment
def show_products_page(source: Source) -> None:
    selection = open_page("Products", source, QUESTIONS, ("kpis", "products"))
    if selection is None:
        return
    roles = {
        role: getattr(selection.roles, role) for role in ITEM_ROLES
        if getattr(selection.roles, role)
    }  # fmt: skip
    if not roles:
        st.info("Choose a product, category or country column under **Columns**.")
        return
    role = next(iter(roles))
    if len(roles) > 1:
        role = st.segmented_control(
            "Analyse by", list(roles), format_func=ITEM_ROLES.get, default=role,
            required=True, key="product-role", persist_state="session",
        )  # fmt: skip
    column = roles[role]
    show_kpis(selection, column)
    show_path(selection)
    revenue = money(selection.currency, "Revenue")
    with st.container(key="wrap_main"):
        left, right = st.columns(2)
        with left:
            show_bar_card(selection, "revenue", column, revenue, "product_bars")
        with right.container(key="card_pareto", height="stretch"):
            show_pareto(selection.without(column), column)
    other = next((c for r, c in roles.items() if r != role and r != "category"), None)
    with st.container(key="wrap_more"):
        left, right = st.columns([3, 2] if other else [1, 0.01])
        with left.container(key="card_trend", height="stretch"):
            st.subheader("Revenue trend of the selection")
            show_trend(selection, "revenue", revenue, "product-trend")
        if other:
            with right:
                show_bar_card(selection, "revenue", other, revenue, "product_split", limit=8)
    with st.container(key="card_growth"):
        show_growth(selection, column, ITEM_ROLES[role])
    with st.container(key="card_table"):
        show_items(selection, column, ITEM_ROLES[role])


def show_kpis(selection: Selection, column: str) -> None:
    labels = kpis.to_labels(selection.source.data[column])

    def measure(rows, name: str) -> float | None:
        revenue = kpis.calculate_by_group(rows, "revenue", labels.loc[rows.index])
        spread = business.measure_concentration(revenue)
        return None if spread is None else getattr(spread, name)

    no_revenue = "No item has positive revenue in this selection."
    show_cards(selection, remember(selection, f"products-{column}", lambda: [
        make_custom_card(
            selection, number("Items with revenue"), lambda rows: measure(rows, "items"),
            "Different items with revenue above zero", source=column, reason=no_revenue,
        ),
        make_custom_card(
            selection, percent("Share of the top 10"), lambda rows: measure(rows, "top_10_share"),
            "Revenue of the 10 strongest items ÷ revenue of all items with revenue", "neutral",
            source=column, reason=no_revenue,
        ),
        make_card(selection, "units_sold", number("Units sold")),
        make_custom_card(
            selection, percent("Share returned"), get_return_rate,
            "Returned value ÷ gross revenue", "down",
            reason="There is no positive revenue in this selection.",
        ),
    ]), "products")  # fmt: skip


def get_ranking(selection: Selection, column: str) -> pd.DataFrame:
    return remember(selection, f"ranking-{column}", lambda: business.rank_items(
        selection.selected, selection.source.data[column]
    ))  # fmt: skip


def show_pareto(selection: Selection, column: str) -> None:
    """Show the cumulative share, which reads the 80/20 rule off one axis."""
    st.subheader("How concentrated is revenue? (ABC)")
    table = get_ranking(selection, column)
    spread = business.measure_concentration(table["revenue"])
    if spread is None:
        st.info("No item has positive revenue in this selection.")
        return
    ranked = table[table["revenue"] > 0].reset_index(drop=True)
    ranked["rank"] = ranked.index + 1
    chart = px.line(
        ranked, x="rank", y="cumulative_share", custom_data=["item", "abc_class"],
        labels={"rank": "Number of items, strongest first",
                "cumulative_share": "Cumulative share of revenue"},
        color_discrete_sequence=[CHART_COLOR],
    )  # fmt: skip
    chart.update_traces(
        line_width=2, mode="lines+markers" if len(ranked) <= 40 else "lines",
        hovertemplate="%{customdata[0]} (class %{customdata[1]})<br>"
        "Top %{x}: %{y:.1%}<extra></extra>",
    )  # fmt: skip
    chart.add_hline(y=business.PARETO_SHARE, line_dash="dot", line_color="gray",
                    annotation_text="80%")  # fmt: skip
    chart.update_yaxes(tickformat=PERCENT_FORMAT, range=[0, 1.05])
    st.plotly_chart(style_chart(chart, 290), width="stretch", key="pareto-chart",
                    config={"displayModeBar": False}, alt="Cumulative share of revenue")  # fmt: skip
    st.caption(
        f"{spread.items_for_80_percent:,} of {spread.items:,} items "
        f"({spread.items_for_80_percent / spread.items:.0%}) bring in 80% of revenue (class A). "
        f"Concentration index (HHI): {spread.hhi:,.0f}.",
        help="HHI is the sum of squared percentage shares: near 0 is spread out, 10,000 is one "
        "item. Above 2,500 is usually called highly concentrated. Items with zero or negative "
        "revenue are not part of this chart. A filter on the analysed column itself does not "
        "change it.",
    )


def show_growth(selection: Selection, column: str, name: str) -> None:
    st.subheader("Growth and decline")
    if selection.earlier is None:
        st.info("Choose a period with earlier data in the toolbar to see changes.")
        return
    labels = selection.source.data[column]
    changes = remember(selection, f"changes-{column}", lambda: business.compare_items(
        selection.selected, selection.earlier, labels
    )).copy()  # fmt: skip
    st.caption(f"Compared with {format_range(*selection.earlier_dates)}. The chart has up to five "
               "items with the largest growth and the largest decline.")  # fmt: skip
    left, right = st.columns(2)
    with left:
        show_change_chart(changes, selection.currency)
    changes["change_percent"] = changes["change_percent"] / 100
    with right:
        show_table(
            changes,
            {"item": name, "current": "This period", "previous": "Earlier", "change": "Change",
             "change_percent": "Change %"},
            make_file_name("item_changes", selection, ".csv"), ("change_percent",),
        )  # fmt: skip


def show_change_chart(changes, currency: str | None) -> None:
    """Show the largest gains and losses."""
    moved = changes[changes["change"] != 0]
    if moved.empty:
        st.write("Nothing changed.")
        return
    gains, losses = moved[moved["change"] > 0], moved[moved["change"] < 0]
    top = moved.loc[[*gains.head(5).index, *losses.tail(5).index]]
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
    chart.update_layout(legend={"orientation": "h", "y": 1.1})
    st.plotly_chart(style_chart(chart, 360), width="stretch", key="change-chart",
                    config={"displayModeBar": False}, alt="Largest growth and decline")  # fmt: skip


def show_items(selection: Selection, column: str, name: str) -> None:
    st.subheader(f"All items by {escape(column)}")
    table = get_ranking(selection, column)
    order = st.segmented_control(
        "Order", ["Highest revenue", "Lowest revenue", "Most returned"],
        default="Highest revenue", required=True, key="product-order",
    )  # fmt: skip
    if order == "Lowest revenue":
        table = table.sort_values("revenue", kind="stable")
    elif order == "Most returned":
        table = table.sort_values("returns_value", kind="stable")
    names = {
        "item": name, "revenue": "Revenue", "share": "Share",
        "cumulative_share": "Cumulative share", "abc_class": "Class", "units": "Units",
        "orders": "Orders", "returns_value": "Returned value",
        "return_rate": "Share returned",
    }  # fmt: skip
    show_table(table, names, make_file_name("items", selection, ".csv"),
               ("share", "cumulative_share", "return_rate"))  # fmt: skip
