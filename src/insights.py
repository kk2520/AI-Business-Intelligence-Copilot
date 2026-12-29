"""Rule-based findings written in plain language, each with its evidence.

Every number comes from the tested functions in kpis, business and customers. The
thresholds below are rules of thumb; they are shown to the user, not hidden.
"""

from dataclasses import dataclass, field
from typing import Literal

import pandas as pd

from src import business, customers, kpis
from src.column_roles import ColumnRoles

Kind = Literal["fact", "risk", "opportunity"]

BIG_CHANGE_PERCENT = 10
HIGH_RETURN_RATE = 0.10
HIGH_TOP_CUSTOMER_SHARE = 0.25
HIGH_COUNTRY_SHARE = 0.60
LOW_COVERAGE = 0.90


@dataclass(frozen=True)
class Insight:
    """One finding. 'action' is a suggestion to consider, not a calculated fact."""

    kind: Kind
    title: str
    text: str
    calculation: str
    action: str = ""
    values: dict[str, float] = field(default_factory=dict)


def find_insights(
    df: pd.DataFrame,
    data: pd.DataFrame,
    roles: ColumnRoles,
    currency: str | None = None,
    earlier: pd.DataFrame | None = None,
) -> list[Insight]:
    """Return the findings for the selected rows; risks come first.

    Args:
        df: The complete dataset, for the names of products, countries and customers.
        data: The selected rows of the result of kpis.prepare_data().
        earlier: The rows of the period to compare with, if there is one.
    """
    if data.empty:
        return []
    found: list[Insight] = []
    if "amount" in data:
        found += _check_change(df, data, roles, currency, earlier)
        found += _check_returns(data, currency)
        found += _check_products(df, data, roles)
        found += _check_countries(df, data, roles)
        found += _check_margin(data, roles)
    if "customer" in data:
        found += _check_customers(df, data, roles, currency)
    order = {"risk": 0, "opportunity": 1, "fact": 2}
    return sorted(found, key=lambda insight: order[insight.kind])


def format_money(value: float, currency: str | None) -> str:
    """Return a readable amount, such as 'AED 1,234'."""
    decimals = 0 if abs(value) >= 1000 else 2
    text = f"{abs(value):,.{decimals}f}"
    sign = "-" if value < 0 and float(text.replace(",", "")) else ""
    return f"{sign}{currency + ' ' if currency else ''}{text}"


def _check_change(df, data, roles, currency, earlier) -> list[Insight]:
    if earlier is None or earlier.empty:
        return []
    now = kpis.calculate_value(data, "revenue")
    before = kpis.calculate_value(earlier, "revenue")
    change = kpis.compare(now, before)
    if change is None or change.percent is None:
        return []
    direction = "grew" if change.absolute >= 0 else "fell"
    text = (
        f"Revenue {direction} by {abs(change.percent):.1f}%, from "
        f"{format_money(before, currency)} to {format_money(now, currency)}."
    )
    drivers = business.explain_revenue_change(data, earlier)
    if drivers:
        text += (
            f" The number of orders explains {format_money(drivers.from_orders, currency)}"
            " of the change and the average order value "
            f"{format_money(drivers.from_order_value, currency)}."
        )
    column = roles.product or roles.category or roles.country
    if column:
        table = business.compare_items(data, earlier, df[column])
        if not table.empty:
            row = table.iloc[0 if change.absolute >= 0 else -1]
            text += (
                f" The largest contribution came from {row['item']} "
                f"({format_money(row['change'], currency)})."
            )
    kind: Kind = "fact"
    action = ""
    if change.percent <= -BIG_CHANGE_PERCENT:
        kind = "risk"
        action = "Check the items with the largest decline before planning promotions."
    elif change.percent >= BIG_CHANGE_PERCENT:
        kind = "opportunity"
        action = "Make sure there is enough stock of the items that grew the most."
    return [
        Insight(
            kind, f"Revenue {direction}", text,
            "Revenue of the selected period compared with the earlier period",
            action, {"now": now, "before": before, "percent": change.percent},
        )  # fmt: skip
    ]


def _check_returns(data, currency) -> list[Insight]:
    returns = business.summarise_returns(data)
    if not returns.value_rate:
        return []
    text = (
        f"Returns and cancellations are worth {format_money(-returns.value, currency)}, "
        f"which is {returns.value_rate:.1%} of gross revenue."
    )
    if returns.returned_orders and returns.order_rate is not None:
        text += (
            f" {returns.returned_orders:,} of the orders ({returns.order_rate:.1%}) "
            "came back, which means a negative total."
        )
    is_high = returns.value_rate >= HIGH_RETURN_RATE
    return [
        Insight(
            "risk" if is_high else "fact",
            "High returns" if is_high else "Returns",
            text,
            "Negative amounts divided by positive amounts",
            "Look at the products with the highest return rate." if is_high else "",
            {"value_rate": returns.value_rate},
        )
    ]


def _check_products(df, data, roles) -> list[Insight]:
    if not roles.product:
        return []
    table = business.rank_items(data, df[roles.product])
    spread = business.measure_concentration(table["revenue"])
    if spread is None or spread.items < 5:
        return []
    top = table.iloc[0]
    share = spread.items_for_80_percent / spread.items
    return [
        Insight(
            "fact",
            "Product concentration",
            f"{spread.items_for_80_percent:,} of {spread.items:,} products "
            f"({share:.0%}) bring in 80% of revenue. The strongest is {top['item']} "
            f"with {top['share']:.1%}.",
            "Products ranked by revenue, shares of all positive revenue",
            "Protect the availability of the top products first.",
            {"share_of_products": share, "top_share": float(top["share"])},
        )
    ]


def _check_countries(df, data, roles) -> list[Insight]:
    if not roles.country:
        return []
    table = business.rank_items(data, df[roles.country])
    active = table[table["revenue"] > 0]
    if len(active) < 2:
        return []
    top = active.iloc[0]
    is_high = top["share"] >= HIGH_COUNTRY_SHARE
    return [
        Insight(
            "risk" if is_high else "fact",
            "Dependence on one market" if is_high else "Largest market",
            f"{top['item']} brings in {top['share']:.1%} of revenue, "
            f"out of {len(active)} markets.",
            "Revenue per country, shares of all positive revenue",
            "Consider growing the next largest markets, such as "
            f"{active.iloc[1]['item']}." if is_high else "",
            {"share": float(top["share"])},
        )
    ]


def _check_margin(data, roles) -> list[Insight]:
    margin = business.calculate(data, roles, "gross_margin")
    if margin is None:
        return []
    losing = margin < 0
    return [
        Insight(
            "risk" if losing else "fact",
            "Selling below cost" if losing else "Gross margin",
            f"The gross margin is {margin:.1%} of revenue.",
            "(Revenue - cost) / revenue, over rows that have both",
            "Review prices and purchase costs." if losing else "",
            {"margin": margin},
        )
    ]


def _check_customers(df, data, roles, currency) -> list[Insight]:
    found = []
    coverage = customers.get_customer_coverage(data)
    if coverage.revenue_share is not None and coverage.revenue_share < LOW_COVERAGE:
        found.append(
            Insight(
                "risk",
                "Sales without a customer",
                f"{1 - coverage.revenue_share:.1%} of gross revenue has no customer ID, "
                "so customer analysis cannot see it.",
                "Positive amounts of rows without a customer / all positive amounts",
                "Record a customer for every sale where possible.",
                {"missing_share": 1 - coverage.revenue_share},
            )
        )
    table = customers.build_customer_table(data, df[roles.customer])
    if "revenue" not in table:
        return found
    spread = business.measure_concentration(table["revenue"])
    if spread and spread.items > 10:
        is_high = spread.top_10_share >= HIGH_TOP_CUSTOMER_SHARE
        found.append(
            Insight(
                "risk" if is_high else "fact",
                "Dependence on a few customers" if is_high else "Customer spread",
                f"The 10 largest of {spread.items:,} customers bring in "
                f"{spread.top_10_share:.1%} of the revenue with a known customer.",
                "Customers ranked by revenue",
                "Stay in close contact with these customers." if is_high else "",
                {"top_10_share": spread.top_10_share},
            )
        )
    scored = customers.score_rfm(table)
    at_risk = scored[scored["segment"] == "At risk"] if not scored.empty else scored
    if len(at_risk):
        found.append(
            Insight(
                "opportunity",
                "Valuable customers to win back",
                f"{len(at_risk):,} customers used to buy often or spend a lot but have "
                f"not bought recently. Together they spent "
                f"{format_money(at_risk['revenue'].sum(), currency)}.",
                "RFM segment 'At risk': low recency score, high frequency or spending",
                "Contact them with a personal offer.",
                {"customers": float(len(at_risk))},
            )
        )
    return found
