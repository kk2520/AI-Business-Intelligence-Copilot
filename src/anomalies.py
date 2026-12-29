"""Find values that differ strongly from what is usual, and say why.

The method is a robust z-score: the distance from the median, divided by the typical
distance (MAD). Unlike an average and a standard deviation, these are not distorted by
the very outliers they should find. A flag is a reason to look, not proof of an error.
"""

import numpy as np
import pandas as pd

from src import kpis

THRESHOLD = 3.5  # The usual limit for robust z-scores (Iglewicz and Hoaglin, 1993).
MIN_CHANGE = 0.25  # Smaller differences are rarely worth a look, however unusual.
MAD_TO_DEVIATION = 1.4826  # Makes the MAD comparable to a standard deviation.
_WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def get_robust_scores(values: pd.Series) -> pd.Series:
    """Return the distance from the median in typical distances; NaN without spread."""
    distance = values - values.median()
    typical = distance.abs().median() * MAD_TO_DEVIATION
    if not typical > 0:
        # More than half of the values are equal: use the average distance instead.
        typical = distance.abs().mean() * 1.2533
    return distance / typical if typical > 0 else distance * np.nan


def find_unusual_periods(history: pd.DataFrame, grain: kpis.Grain) -> pd.DataFrame:
    """Compare every period with its neighbours; days with the same weekday around them.

    Args:
        history: Complete periods with the columns period and value.

    Returns:
        period, value, expected, change, score, kind ("Spike" or "Drop") and reason,
        most unusual first.
    """
    table = history.reset_index(drop=True).copy()
    columns = ["period", "value", "expected", "change", "score", "kind", "reason"]
    # When most periods are empty, "usual" is zero and every sale would stand out.
    if len(table) < 8 or (table["value"] != 0).mean() < 0.5:
        return pd.DataFrame(columns=columns)
    if grain == "day":
        groups = table["period"].dt.day_of_week
        around = table.groupby(groups)["value"].transform(lambda v: _median_of_others(v, 4))
    else:
        around = _median_of_others(table["value"], 3)
    table["expected"] = around
    # Large values also vary more, so the size of the change is compared.
    rest = table["value"] - around
    table["score"] = get_robust_scores(rest)
    table["change"] = rest / around.abs().where(around != 0)
    is_unusual = table["score"].abs() > THRESHOLD
    is_unusual &= table["change"].abs().fillna(np.inf) >= MIN_CHANGE
    found = table[is_unusual].copy()
    found["kind"] = np.where(found["value"] > found["expected"], "Spike", "Drop")
    found["reason"] = [
        _explain_period(row, grain) + _explain_season(table["change"], position, grain)
        for position, row in zip(found.index, found.to_dict("records"))
    ]
    order = found["score"].abs().sort_values(ascending=False).index
    return found.loc[order, columns].reset_index(drop=True)


def _median_of_others(values: pd.Series, reach: int) -> pd.Series:
    """Return the median of the values up to `reach` places before and after each one."""
    array = values.to_numpy(dtype="float64")
    medians = []
    for i in range(len(array)):
        # At the edges the window moves, so that there are always enough neighbours.
        first = min(max(0, i - reach), max(0, len(array) - 2 * reach - 1))
        window = np.arange(first, min(len(array), first + 2 * reach + 1))
        medians.append(np.nanmedian(array[window[window != i]]) if len(window) > 1 else np.nan)
    return pd.Series(medians, index=values.index)


def _explain_period(row: dict, grain: str) -> str:
    what = f"{_WEEKDAYS[row['period'].day_of_week]}s" if grain == "day" else f"{grain}s"
    usual = f"the {what} around it (median {row['expected']:,.0f})"
    if row["expected"] == 0:
        return f"{row['value']:,.0f}, while {usual} have nothing."
    direction = "above" if row["value"] > row["expected"] else "below"
    return f"{abs(row['change']):.0%} {direction} {usual}."


def _explain_season(changes: pd.Series, position: int, grain: str) -> str:
    """Mention when the same period one year earlier or later was just as unusual."""
    year = {"week": 52, "month": 12, "quarter": 4}.get(grain)
    if year is None:
        return ""
    for other in (position - year, position + year):
        same_side = changes.get(other, 0) * np.sign(changes[position])
        if same_side >= MIN_CHANGE:
            return " It was similar a year apart, so this may be a yearly pattern."
    return ""


def find_outliers(values: pd.Series, what: str, limit: int = 50) -> pd.DataFrame:
    """Find unusually large or small values among orders, customers or products.

    Values above zero are compared on a logarithmic scale, because business amounts
    are skewed: a few large customers are normal, one a hundred times larger is not.

    Args:
        values: One value for every order, customer or product, with its name as index.
        what: The plural for the explanation, such as "orders".

    Returns:
        name, value, times_usual, score and reason, unusually large values first.
    """
    columns = ["name", "value", "times_usual", "score", "reason"]
    values = values[values > 0].dropna()
    if len(values) < 20:
        return pd.DataFrame(columns=columns)
    scores = get_robust_scores(np.log(values))
    found = scores[scores.abs() > THRESHOLD]
    found = found.sort_values(ascending=False).head(limit)
    median = values.median()
    rows = [
        (name, values[name], values[name] / median, score,
         f"{_describe_ratio(values[name] / median)} the median of all {what} ({median:,.2f}).")
        for name, score in found.items()
    ]  # fmt: skip
    return pd.DataFrame(rows, columns=columns)


def _describe_ratio(ratio: float) -> str:
    return f"{ratio:,.1f} times" if ratio >= 1 else f"{ratio:.1%} of"


def find_changed_items(
    data: pd.DataFrame, labels: pd.Series, last_month: pd.Timestamp, months: int = 6
) -> pd.DataFrame:
    """Find items whose revenue in the last full month broke with their own past.

    Args:
        data: Prepared data with dates and amounts.
        labels: The product or category of every row.
        last_month: The first day of the last complete month.

    Returns:
        item, usual, latest, change, score and reason, largest change in money first.
    """
    columns = ["item", "usual", "latest", "change", "score", "reason"]
    dates = data["date"].dt.tz_localize(None)
    starts = kpis.get_period_starts(dates, "month")
    first = last_month - pd.DateOffset(months=months)
    in_range = (starts >= first) & (starts <= last_month) & data["amount"].notna()
    names = labels.reindex(data.index)[in_range]
    if names.empty:
        return pd.DataFrame(columns=columns)
    table = data["amount"][in_range].groupby([names.astype("str"), starts[in_range]]).sum()
    wide = table.astype("float64").unstack(fill_value=0.0)
    every_month = pd.date_range(first, last_month, freq="MS")
    wide = wide.reindex(columns=every_month, fill_value=0.0)
    past, latest = wide.iloc[:, :-1], wide.iloc[:, -1]
    # Items that sold in few months have no usual level.
    is_regular = (past > 0).sum(axis=1) >= max(3, months - 1)
    past, latest = past[is_regular], latest[is_regular]
    if past.empty:
        return pd.DataFrame(columns=columns)
    usual = past.median(axis=1)
    typical = past.sub(usual, axis=0).abs().median(axis=1) * MAD_TO_DEVIATION
    # Half a dozen months can look steadier than an item really is.
    typical = typical.clip(lower=0.1 * usual.abs())
    difference = latest - usual
    result = pd.DataFrame(
        {"item": usual.index, "usual": usual.to_numpy(), "latest": latest.to_numpy(),
         "change": difference.to_numpy(), "score": (difference / typical).to_numpy()}
    )  # fmt: skip
    result = result[(result["score"].abs() > THRESHOLD)
                    & (result["change"].abs() >= MIN_CHANGE * result["usual"].abs())]  # fmt: skip
    result["reason"] = [
        f"{'Above' if row.change > 0 else 'Below'} its usual {row.usual:,.0f} per month "
        f"(median of the {months} months before)."
        for row in result.itertuples()
    ]
    order = result["change"].abs().sort_values(ascending=False).index
    return result.loc[order, columns].reset_index(drop=True)
