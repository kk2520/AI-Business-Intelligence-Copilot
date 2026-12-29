"""Sales, product and financial analysis built on the KPI formulas in kpis.py.

Every function takes the result of kpis.prepare_data() (or selected rows of it), so
filters and return handling are the same everywhere. Nothing here knows Streamlit.
"""

from dataclasses import dataclass
from typing import Literal

import pandas as pd

from src import kpis
from src.column_roles import ColumnRoles
from src.kpis import KpiKey

PARETO_SHARE = 0.8
Status = Literal["actual", "estimated", "unavailable"]

SALES_KPIS: tuple[KpiKey, ...] = (
    "revenue", "gross_revenue", "returns_value", "orders", "average_order_value",
    "units_sold",
)  # fmt: skip
FINANCE_KPIS: tuple[KpiKey, ...] = (
    "revenue", "cost", "gross_profit", "gross_margin", "budget",
)  # fmt: skip


@dataclass(frozen=True)
class MetricStatus:
    """One line of the list that says what can and cannot be calculated."""

    name: str
    status: Status
    detail: str


@dataclass(frozen=True)
class ReturnSummary:
    """Cancelled and returned orders among the selected rows."""

    returned_orders: int | None  # None without an order column.
    order_rate: float | None  # Returned orders / all orders.
    value: float | None  # Zero or negative.
    value_rate: float | None  # Returned value / gross revenue.


@dataclass(frozen=True)
class Concentration:
    """How much of the revenue comes from how few products or customers."""

    items: int  # Items with positive revenue.
    items_for_80_percent: int
    top_10_share: float
    hhi: float  # 0 (spread out) to 10,000 (a single item).


@dataclass(frozen=True)
class RevenueDrivers:
    """Why revenue changed. The three effects add up to the change exactly."""

    change: float
    from_orders: float
    from_order_value: float
    from_other: float  # Rows without an order ID.


def calculate(data: pd.DataFrame, roles: ColumnRoles, kpi: KpiKey) -> float | None:
    """Return one KPI, or None when a column is missing or has no values."""
    if kpis.get_missing_requirement(roles, kpi):
        return None
    needed = {
        "cost": ["cost"], "budget": ["budget"], "gross_profit": ["amount", "cost"],
        "gross_margin": ["amount", "cost"], "orders": ["order"],
        "customers": ["customer"], "units_sold": ["quantity"],
        "average_order_value": ["amount", "order"],
    }.get(kpi, ["amount"])  # fmt: skip
    if not set(needed) <= set(data.columns):
        return None  # For example a cost that only exists in another currency.
    return kpis.calculate_value(data, kpi)


def summarise_returns(data: pd.DataFrame) -> ReturnSummary:
    """Count returned orders and add up returned value.

    A returned order has a negative total. Returned value also includes negative
    lines inside normal orders.
    """
    returned = rate = value = value_rate = None
    if "order" in data:
        returned = kpis.count_returned_orders(data)
        orders = int(data["order"].nunique())
        rate = returned / orders if orders else None
    if "amount" in data:
        value = kpis.calculate_value(data, "returns_value")
        gross = kpis.calculate_value(data, "gross_revenue")
        if gross and value is not None:
            value_rate = -value / gross
    return ReturnSummary(returned, rate, value, value_rate)


def rank_items(data: pd.DataFrame, labels: pd.Series) -> pd.DataFrame:
    """Return one row per product (or any other label), highest revenue first.

    Columns: item, revenue, units, orders, returns_value, return_rate, share,
    cumulative_share, abc_class. Shares only use items with positive revenue, because
    returns would otherwise push a share above 100%. Class A holds the items that
    together reach 80% of revenue, B the next 15% and C the rest.
    """
    groups = kpis.to_labels(labels.loc[data.index])
    table = pd.DataFrame(index=pd.Index(sorted(groups.unique()), name="item"))
    measures: list[KpiKey] = ["revenue", "gross_revenue", "returns_value"]
    measures += ["units_sold"] if "quantity" in data else []
    measures += ["orders"] if "order" in data else []
    for kpi in measures:
        table[kpi] = kpis.calculate_by_group(data, kpi, groups)
    table = table.rename(columns={"units_sold": "units"})
    table = table.sort_values("revenue", ascending=False, kind="stable")

    gross = table.pop("gross_revenue")
    table["return_rate"] = -table["returns_value"] / gross.where(gross > 0)
    positive = table["revenue"].clip(lower=0)
    total = positive.sum()
    table["share"] = positive / total if total else float("nan")
    table["cumulative_share"] = table["share"].cumsum()
    # An item belongs to the class in which it starts, so class A reaches 80%.
    before = table["cumulative_share"] - table["share"]
    is_ranked = table["revenue"] > 0
    table["abc_class"] = "C"
    # The small margin absorbs rounding errors of added decimals.
    table.loc[is_ranked & (before < 0.95 - 1e-9), "abc_class"] = "B"
    table.loc[is_ranked & (before < PARETO_SHARE - 1e-9), "abc_class"] = "A"
    return table.reset_index()


def measure_concentration(revenue: pd.Series) -> Concentration | None:
    """Measure concentration over items with positive revenue; None without any.

    HHI is the sum of the squared percentage shares.
    """
    positive = revenue[revenue > 0].sort_values(ascending=False)
    if positive.empty:
        return None
    shares = positive / positive.sum()
    needed = int((shares.cumsum() < PARETO_SHARE - 1e-9).sum()) + 1
    return Concentration(
        items=len(shares),
        items_for_80_percent=needed,
        top_10_share=float(shares.head(10).sum()),
        hhi=float(((100 * shares) ** 2).sum()),
    )


def compare_items(
    current: pd.DataFrame, previous: pd.DataFrame, labels: pd.Series,
    kpi: KpiKey = "revenue",
) -> pd.DataFrame:
    """Return the change of every item between two periods, largest gain first.

    An item without rows in a period counts as 0 there. Items whose amounts are
    blank in one period are left out, because their change is unknown. 'change_percent'
    is missing when the earlier value was zero or negative.
    """
    now = kpis.calculate_by_group(current, kpi, kpis.to_labels(labels.loc[current.index]))
    before = kpis.calculate_by_group(
        previous, kpi, kpis.to_labels(labels.loc[previous.index])
    )
    unknown = now.index[now.isna()].union(before.index[before.isna()])
    table = pd.DataFrame({"current": now, "previous": before}).drop(unknown).fillna(0.0)
    table["change"] = table["current"] - table["previous"]
    base = table["previous"].where(table["previous"] > 0)
    table["change_percent"] = 100 * table["change"] / base
    table = table.rename_axis("item").reset_index()
    return table.sort_values(["change", "item"], ascending=[False, True], ignore_index=True)


def explain_revenue_change(
    current: pd.DataFrame, previous: pd.DataFrame
) -> RevenueDrivers | None:
    """Split a revenue change into more orders and more revenue per order.

    from_orders = change in orders x earlier average order value
    from_order_value = change in average order value x current orders
    None when either period has no orders or no revenue.
    """
    if "order" not in current or "amount" not in current:
        return None
    values = {}
    for name, data in (("now", current), ("before", previous)):
        average = kpis.calculate_value(data, "average_order_value")
        total = kpis.calculate_value(data, "revenue")
        if average is None or total is None:
            return None
        # The divisor of the average: counted orders that have an amount.
        orders = data["order"].where(data["amount"].notna() & data["counts_as_order"])
        values[name] = (int(orders.nunique()), average, total)
    (orders, average, total), (old_orders, old_average, old_total) = (
        values["now"], values["before"],
    )  # fmt: skip
    from_orders = (orders - old_orders) * old_average
    from_value = (average - old_average) * orders
    change = total - old_total
    return RevenueDrivers(
        change, from_orders, from_value, change - from_orders - from_value
    )


def list_metric_status(data: pd.DataFrame, roles: ColumnRoles) -> list[MetricStatus]:
    """Say which financial metrics are actual, estimated or cannot be calculated."""
    names: dict[KpiKey, str] = {
        "revenue": "Net revenue", "gross_revenue": "Gross revenue", "cost": "Cost",
        "gross_profit": "Gross profit", "gross_margin": "Gross margin",
        "budget": "Budget versus actual",
    }  # fmt: skip
    result = []
    for kpi, name in names.items():
        reason = kpis.get_missing_requirement(roles, kpi)
        if not reason and calculate(data, roles, kpi) is None:
            reason = "The selected rows have no values in this currency."
        if reason:
            result.append(MetricStatus(name, "unavailable", reason))
            continue
        detail = "Calculated from your data."
        if kpi in ("gross_profit", "gross_margin"):
            both = int((data["amount"].notna() & data["cost"].notna()).sum())
            detail = f"Uses the {both:,} of {len(data):,} rows with revenue and cost."
        result.append(MetricStatus(name, "actual", detail))
    result.append(
        MetricStatus(
            "Cash flow", "unavailable",
            "Needs payment dates and all cash movements. Sales and costs only show "
            "what was invoiced, not what was paid.",
        )  # fmt: skip
    )
    return result


# These add up over groups, so a share of the total makes sense.
ADDITIVE_KPIS = ("revenue", "gross_revenue", "units_sold", "cost", "gross_profit")


def compare_groups(
    data: pd.DataFrame, labels: pd.Series, kpi: KpiKey, earlier: pd.DataFrame | None = None
) -> pd.DataFrame:
    """Return a KPI for every group with its share and its change, highest first.

    Columns: category, value, share, previous, change_percent. A share is only given for
    KPIs that add up, and a change in percent only when the earlier value was positive.
    """
    table = kpis.calculate_breakdown(data, kpi, labels)
    total = kpis.calculate_value(data, kpi) if kpi in ADDITIVE_KPIS else None
    table["share"] = table["value"] / total if total and total > 0 else float("nan")
    table["previous"] = float("nan")
    if earlier is not None:
        groups = kpis.to_labels(labels.loc[earlier.index])
        before = kpis.calculate_by_group(earlier, kpi, groups)
        table["previous"] = table["category"].map(before).astype("float64")
        if kpis.is_total(kpi):  # Without rows, the earlier total was zero.
            table.loc[~table["category"].isin(before.index), "previous"] = 0.0
    base = table["previous"].where(table["previous"] > 0)
    table["change_percent"] = 100 * (table["value"] - table["previous"]) / base
    return table


@dataclass(frozen=True)
class ProfitStep:
    """One step from gross revenue to profit. Changes are negative when they reduce it."""

    name: str
    value: float
    is_total: bool


def explain_profit(data: pd.DataFrame, roles: ColumnRoles) -> list[ProfitStep]:
    """Return the steps from gross revenue to gross profit; they always add up.

    Gross profit only covers rows that have both revenue and cost, so revenue without a
    cost is its own step. Without any costs, the steps end at net revenue.
    """
    gross = calculate(data, roles, "gross_revenue")
    returns = calculate(data, roles, "returns_value")
    revenue = calculate(data, roles, "revenue")
    if gross is None or returns is None or revenue is None:
        return []
    steps = [ProfitStep("Gross revenue", gross, True), ProfitStep("Returns", returns, False),
             ProfitStep("Net revenue", revenue, True)]  # fmt: skip
    profit = calculate(data, roles, "gross_profit")
    if profit is None:
        return steps
    both = data[data["amount"].notna() & data["cost"].notna()]
    covered = kpis.calculate_value(both, "revenue") or 0.0
    if abs(revenue - covered) >= 0.01:
        steps.append(ProfitStep("Revenue without a cost", covered - revenue, False))
    steps.append(ProfitStep("Cost", profit - covered, False))
    return [*steps, ProfitStep("Gross profit", profit, True)]
