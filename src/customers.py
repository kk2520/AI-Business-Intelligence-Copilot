"""Customer analysis: RFM segments, retention, cohorts, churn risk and value.

All functions use the result of kpis.prepare_data(). Rows without a customer cannot
be assigned to anyone and are left out; get_customer_coverage() says how many.
"""

from dataclasses import dataclass

import pandas as pd

from src import kpis

MIN_CUSTOMERS_FOR_RFM = 5
SEGMENTS = {
    "Champions": "Bought recently, buy often and spend the most",
    "Loyal": "Buy often and are still active",
    "Promising": "Active with average frequency or spending",
    "New or occasional": "Bought recently, but only a few times",
    "At risk": "Used to buy often or spend a lot, but not recently",
    "Inactive": "Bought rarely and not recently",
}


@dataclass(frozen=True)
class Coverage:
    """How much of the data can be assigned to a customer."""

    rows: int
    rows_with_customer: int
    revenue_share: float | None  # None without revenue.


@dataclass(frozen=True)
class CustomerValue:
    """An ESTIMATE of customer value; see estimate_customer_value()."""

    yearly_revenue_per_customer: float
    years: float
    margin: float | None
    lifetime_value: float
    observed_days: int


@dataclass(frozen=True)
class CustomerSummary:
    """Averages over all customers. None when the column is missing or nobody bought."""

    customers: int
    returning_share: float | None  # Customers with two or more orders / buyers.
    orders_per_customer: float | None
    revenue_per_customer: float | None


def summarise_customers(table: pd.DataFrame) -> CustomerSummary:
    """Summarise the result of build_customer_table().

    A customer with only returns counts as a customer but not as a buyer.
    """
    average = lambda name: (  # noqa: E731
        float(table[name].mean()) if name in table and table[name].notna().any() else None
    )
    returning = None
    if "orders" in table and (table["orders"] > 0).any():
        returning = float((table.loc[table["orders"] > 0, "orders"] > 1).mean())
    return CustomerSummary(len(table), returning, average("orders"), average("revenue"))


def get_customer_coverage(data: pd.DataFrame) -> Coverage:
    """Say how many rows, and how much gross revenue, have a customer."""
    known = data["customer"].notna()
    share = None
    if "amount" in data:
        amounts = data["amount"].clip(lower=0)
        total = amounts.sum()
        share = float(amounts[known].sum() / total) if total else None
    return Coverage(len(data), int(known.sum()), share)


def build_customer_table(data: pd.DataFrame, labels: pd.Series) -> pd.DataFrame:
    """Return one row per customer, highest revenue first.

    Columns: customer, orders, revenue, units, average_order_value, first_purchase,
    last_purchase, days_since_last. Dates only use purchases: a return is not a
    purchase. Days count back from the newest date in the data, not from today.
    Without an order column, 'orders' holds the number of days with a purchase.
    """
    rows = data[data["customer"].notna()]
    groups = kpis.to_labels(labels.loc[rows.index]).rename("customer")
    table = pd.DataFrame(index=pd.Index(sorted(groups.unique()), name="customer"))
    purchases = rows[_is_purchase(rows)]
    purchase_groups = groups.loc[purchases.index]
    if "order" in rows:
        table["orders"] = kpis.calculate_by_group(rows, "orders", groups)
    elif "date" in rows:
        days = purchases["date"].dt.normalize()
        table["orders"] = days.groupby(purchase_groups).nunique()
        table["orders"] = table["orders"].fillna(0)
    if "amount" in rows:
        table["revenue"] = kpis.calculate_by_group(rows, "revenue", groups)
        if "order" in rows:
            table["average_order_value"] = kpis.calculate_by_group(
                rows, "average_order_value", groups
            )
    if "quantity" in rows:
        table["units"] = kpis.calculate_by_group(rows, "units_sold", groups)
    if "date" in rows:
        dates = purchases["date"].groupby(purchase_groups)
        table["first_purchase"] = dates.min()
        table["last_purchase"] = dates.max()
        newest = data["date"].max()
        table["days_since_last"] = (
            newest.normalize() - table["last_purchase"].dt.normalize()
        ).dt.days
    order = "revenue" if "revenue" in table else "orders" if "orders" in table else None
    if order:
        table = table.sort_values(order, ascending=False, kind="stable")
    return table.reset_index()


def _is_purchase(data: pd.DataFrame) -> pd.Series:
    if "counts_as_order" in data:
        return data["counts_as_order"]
    if "amount" in data:
        return ~(data["amount"] < 0)
    return pd.Series(True, index=data.index)


def score_rfm(table: pd.DataFrame) -> pd.DataFrame:
    """Add r, f and m scores (1 worst, 5 best) and a segment to each customer.

    Scores divide the customers into fifths by days since the last purchase, number
    of orders and revenue. Customers with equal values always share a score. Customers
    without a purchase (only returns) are left out. Returns an empty table when there
    are fewer than 5 customers or a needed column is missing.
    """
    needed = {"days_since_last", "orders", "revenue"}
    if not needed <= set(table.columns):
        return table.head(0)
    scored = table.dropna(subset=list(needed))
    scored = scored[scored["orders"] > 0].copy()
    if len(scored) < MIN_CUSTOMERS_FOR_RFM:
        return table.head(0)
    scored["r"] = _to_fifths(-scored["days_since_last"])
    scored["f"] = _to_fifths(scored["orders"])
    scored["m"] = _to_fifths(scored["revenue"])
    scored["segment"] = [
        _get_segment(r, f, m) for r, f, m in zip(scored["r"], scored["f"], scored["m"])
    ]
    return scored


def _to_fifths(values: pd.Series) -> pd.Series:
    position = values.rank(method="average", pct=True)
    # The rounding keeps 0.6 x 5 from becoming 3.0000000000000004, which is a 4.
    return (position * 5).round(9).apply(lambda p: -(-p // 1)).clip(1, 5).astype(int)


def _get_segment(r: int, f: int, m: int) -> str:
    if r >= 4 and f >= 4 and m >= 4:
        return "Champions"
    if r >= 3 and f >= 4:
        return "Loyal"
    if r <= 2:
        return "At risk" if f >= 4 or m >= 4 else "Inactive"
    if r >= 4 and f <= 2:
        return "New or occasional"
    return "Promising"


def summarise_segments(scored: pd.DataFrame) -> pd.DataFrame:
    """Return customers, revenue and shares per segment, in a fixed order."""
    groups = scored.groupby("segment")
    table = pd.DataFrame(
        {
            "customers": groups.size(),
            "revenue": groups["revenue"].sum(),
            "average_days_since_last": groups["days_since_last"].mean(),
            "average_orders": groups["orders"].mean(),
        }
    )
    table = table.reindex([name for name in SEGMENTS if name in table.index])
    table["customer_share"] = table["customers"] / table["customers"].sum()
    total = table["revenue"].sum()
    table["revenue_share"] = table["revenue"] / total if total > 0 else float("nan")
    return table.rename_axis("segment").reset_index()


def count_new_and_returning(data: pd.DataFrame, grain: kpis.Grain) -> pd.DataFrame:
    """Return active, new and returning customers per period.

    A customer is new in the period of their first purchase in the data. Pass data
    without a date filter, or everyone would look new. In the first period all
    customers are new, because earlier purchases are not in the data.
    """
    active = _get_activity(data, grain)
    if active.empty:
        return pd.DataFrame(columns=["period", "active", "new", "returning"])
    result = active.groupby("period").agg(
        active=("customer", "size"), new=("is_new", "sum")
    )
    result["returning"] = result["active"] - result["new"]
    return result.reset_index()


def _get_activity(data: pd.DataFrame, grain: kpis.Grain) -> pd.DataFrame:
    """Return one row per customer and period with a purchase."""
    rows = data[data["customer"].notna() & data["date"].notna()]
    rows = rows[_is_purchase(rows)]
    dates = rows["date"].dt.tz_localize(None)
    active = pd.DataFrame(
        {
            "customer": rows["customer"],
            "period": kpis.get_period_starts(dates, grain),
        }
    ).drop_duplicates()
    active["first"] = active.groupby("customer")["period"].transform("min")
    active["is_new"] = active["period"] == active["first"]
    return active


def calculate_retention(data: pd.DataFrame) -> pd.DataFrame:
    """Return the share of each month's customers who bought again the next month.

    The last month is left out because its next month is not in the data, and so is
    the month before it when the data stops partway through the last month.
    """
    active = _get_activity(data, "month")
    columns = ["period", "customers", "retained", "retention"]
    if active.empty:
        return pd.DataFrame(columns=columns)
    following = active[["customer", "period"]].copy()
    following["period"] = following["period"] - pd.DateOffset(months=1)
    kept = active.merge(following, on=["customer", "period"])
    result = active.groupby("period").size().rename("customers").to_frame()
    result["retained"] = kept.groupby("period").size()
    result["retained"] = result["retained"].fillna(0).astype(int)
    result["retention"] = result["retained"] / result["customers"]
    last_full = _get_last_full_month(data)
    next_month = result.index + pd.DateOffset(months=1)
    return result[next_month <= last_full].reset_index()[columns]


def _get_last_full_month(data: pd.DataFrame) -> pd.Timestamp:
    newest = data["date"].dt.tz_localize(None).max()
    month = newest.normalize().replace(day=1)
    is_complete = (newest + pd.Timedelta(days=1)).month != newest.month
    return month if is_complete else month - pd.DateOffset(months=1)


def build_cohorts(data: pd.DataFrame) -> pd.DataFrame:
    """Return cohort retention: rows are first months, columns months since then.

    Column 'customers' is the cohort size. Values are shares of it (month 0 is always
    1). Months that are not completely in the data yet are missing, not zero.
    """
    active = _get_activity(data, "month")
    if active.empty:
        return pd.DataFrame()
    months = active["period"].dt.year * 12 + active["period"].dt.month
    first = active["first"].dt.year * 12 + active["first"].dt.month
    active["age"] = months - first
    counts = active.pivot_table(
        index="first", columns="age", values="customer", aggfunc="count"
    )
    counts = counts.reindex(columns=range(int(active["age"].max()) + 1)).fillna(0)
    sizes = counts[0]
    shares = counts.div(sizes, axis=0)
    last_full = _get_last_full_month(data)
    for age in shares.columns[1:]:
        reached = shares.index + pd.DateOffset(months=int(age))
        shares.loc[reached > last_full, age] = float("nan")
    shares = shares.dropna(axis=1, how="all")
    shares.insert(0, "customers", sizes.astype(int))
    return shares.rename_axis(index="cohort", columns=None)


def suggest_inactive_days(data: pd.DataFrame) -> int:
    """Suggest after how many days without a purchase a customer is unusual.

    90% of all repeat purchases happened within this time. The result stays between
    30 and 365 days; without repeat purchases it is 90.
    """
    rows = data[data["customer"].notna() & data["date"].notna()]
    rows = rows[_is_purchase(rows)]
    days = pd.DataFrame(
        {"customer": rows["customer"], "day": rows["date"].dt.normalize()}
    ).drop_duplicates()
    days = days.sort_values(["customer", "day"])
    gaps = days.groupby("customer")["day"].diff().dt.days.dropna()
    return 90 if gaps.empty else int(min(max(gaps.quantile(0.9), 30), 365))


def estimate_customer_value(
    table: pd.DataFrame, data: pd.DataFrame, years: float, margin: float | None = None
) -> CustomerValue | None:
    """ESTIMATE the value of an average customer over an assumed number of years.

    value = revenue per customer and year x years (x gross margin when known)

    The years are the user's assumption, not a result. None when the data covers
    fewer than 90 days, which is too short to turn into a yearly figure.
    """
    span = kpis.get_date_span(data["date"]) if "date" in data else None
    if span is None or "revenue" not in table or table.empty:
        return None
    observed = (span[1] - span[0]).days + 1
    if observed < 90:
        return None
    yearly = float(table["revenue"].sum()) / len(table) / (observed / 365.25)
    value = yearly * years * (1 if margin is None else margin)
    return CustomerValue(yearly, years, margin, value, observed)
