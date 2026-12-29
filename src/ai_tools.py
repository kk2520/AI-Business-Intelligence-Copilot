"""The approved calculations that the Copilot may use.

The Copilot (Claude or the offline rules) can only pick a tool and its arguments.
This module checks the arguments, runs the tested Python function and returns the
result. Nothing from a model is ever executed as code.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import pandas as pd

from src import anomalies, business, customers, forecasting, insights, kpis
from src.column_roles import ColumnRoles

MAX_ROWS = 25  # The most rows of one result that are sent to a model.
MAX_LABEL_LENGTH = 80
DIMENSIONS = ("product", "category", "country", "customer")
KPI_NAMES: dict[str, str] = {
    "revenue": "Net revenue", "gross_revenue": "Gross revenue",
    "returns_value": "Returned value", "orders": "Orders",
    "average_order_value": "Average order value", "customers": "Customers",
    "units_sold": "Units sold", "cost": "Cost", "gross_profit": "Gross profit",
    "gross_margin": "Gross margin",
}  # fmt: skip
# Totals that make sense to forecast; averages and rates do not add up.
FORECAST_KPIS = ("revenue", "orders", "units_sold", "customers", "gross_profit")
MONEY_KPIS = {
    "revenue", "gross_revenue", "returns_value", "average_order_value", "cost",
    "gross_profit",
}  # fmt: skip


class ToolError(Exception):
    """A request that cannot be calculated. The message is safe to show."""


@dataclass(frozen=True)
class Dataset:
    """Everything the tools may read."""

    name: str
    df: pd.DataFrame
    data: pd.DataFrame  # The result of kpis.prepare_data() for the complete dataset.
    roles: ColumnRoles
    currency: str | None = None
    # The filters of the toolbar. They are defaults: a period or a value named in the
    # question replaces them. Everything the answer covers is stated in its title.
    period: tuple[date, date] | None = None  # None: all data
    values: dict[str, tuple[str, ...]] = field(default_factory=dict)  # Column -> values
    comparison: str = "previous"  # Or "last_year"

    @property
    def span(self) -> tuple[date, date] | None:
        return kpis.get_date_span(self.data["date"]) if "date" in self.data else None


@dataclass(frozen=True)
class ToolResult:
    """The outcome of one calculation, for the user and for the model."""

    tool: str
    arguments: dict[str, Any]
    title: str
    calculation: str
    values: dict[str, Any] = field(default_factory=dict)
    table: pd.DataFrame | None = None  # Shown to the user, complete.
    chart: tuple[str, str, str] | None = None  # (kind, x column, y column)
    notes: tuple[str, ...] = ()
    hidden_column: str | None = None  # Holds personal data; the model gets aliases.
    text_limit: int = MAX_LABEL_LENGTH

    def for_model(self) -> dict[str, Any]:
        """Return the part that may leave this computer: summaries, no customer IDs."""
        result: dict[str, Any] = {
            "title": self.title, "calculation": self.calculation, "values": self.values,
            "notes": list(self.notes),
        }  # fmt: skip
        if self.table is not None:
            rows = self.table.head(MAX_ROWS).copy()
            if self.hidden_column:
                rows[self.hidden_column] = [f"Customer {n}" for n in range(1, len(rows) + 1)]
            result["rows"] = [
                {str(k): _to_json(v, self.text_limit) for k, v in row.items()}
                for row in rows.to_dict("records")
            ]
            if len(self.table) > len(rows):
                result["notes"].append(f"First {len(rows)} of {len(self.table)} rows.")
        return result


def _to_json(value: Any, text_limit: int = MAX_LABEL_LENGTH) -> Any:
    """Return a value that JSON can store, with a readable precision."""
    if isinstance(value, pd.Timestamp):
        return value.date().isoformat()
    if isinstance(value, str):
        return value[:text_limit]
    if value is None or pd.isna(value):
        return None
    if isinstance(value, bool):
        return value
    number = float(value)
    return int(number) if number.is_integer() else round(number, 4)


# --------------------------------------------------------------------------
# Checking arguments
# --------------------------------------------------------------------------


def _read_date(value: Any, name: str) -> date | None:
    if value in (None, ""):
        return None
    try:
        return date.fromisoformat(str(value))
    except ValueError as error:
        raise ToolError(f"{name} must be a date such as 2026-01-31.") from error


def _read_choice(value: Any, choices, name: str) -> str:
    if value not in choices:
        raise ToolError(f"{name} must be one of: {', '.join(choices)}.")
    return value


def _read_limit(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_ROWS:
        raise ToolError(f"limit must be a whole number from 1 to {MAX_ROWS}.")
    return value


def _select(
    dataset: Dataset, arguments: dict[str, Any], ignored: str | None = None
) -> tuple[pd.DataFrame, kpis.Filters]:
    """Return the rows for the start, end and filters of a request.

    Args:
        ignored: A column whose toolbar filter is not used, because the request compares
            its values.
    """
    start = _read_date(arguments.get("start"), "start")
    end = _read_date(arguments.get("end"), "end")
    if start is None and end is None and dataset.period:
        start, end = dataset.period
    if start and end and start > end:
        raise ToolError("start must not be after end.")
    if (start or end) and dataset.span is None:
        raise ToolError("This dataset has no date column, so periods are not available.")
    values = {c: v for c, v in dataset.values.items() if v and c != ignored}
    for item in arguments.get("filters") or []:
        if not isinstance(item, dict) or not {"dimension", "values"} <= set(item):
            raise ToolError("Each filter needs a dimension and values.")
        dimension = _read_choice(item["dimension"], ("product", "category", "country"),
                                 "dimension")  # fmt: skip
        column = _get_column(dataset, dimension)
        options = {label.casefold(): label for label in kpis.get_filter_options(dataset.df[column])}
        chosen = []
        for value in item["values"]:
            label = options.get(str(value).strip().casefold())
            if label is None:
                raise ToolError(f"'{value}' was not found in {column}.")
            chosen.append(label)
        values[column] = tuple(chosen)
    filters = kpis.Filters(start, end, values)
    mask = kpis.get_filter_mask(dataset.df, filters, dataset.roles.date)
    return dataset.data[mask], filters


def _get_column(dataset: Dataset, dimension: str) -> str:
    column = getattr(dataset.roles, dimension)
    if column is None:
        raise ToolError(f"This dataset has no {dimension} column.")
    return column


def _check_kpi(dataset: Dataset, kpi: Any) -> str:
    _read_choice(kpi, KPI_NAMES, "kpi")
    reason = kpis.get_missing_requirement(dataset.roles, kpi)
    if reason:
        raise ToolError(f"{KPI_NAMES[kpi]} is not available. {reason}")
    if business.calculate(dataset.data, dataset.roles, kpi) is None:
        raise ToolError(f"{KPI_NAMES[kpi]} has no values in this dataset.")
    return kpi


def _describe(filters: kpis.Filters, dataset: Dataset) -> str:
    """Return the period and filters in words."""
    span = dataset.span
    parts = []
    if span:
        start, end = filters.start or span[0], filters.end or span[1]
        parts.append(f"{start} to {end}")
    parts += _name_values(dataset, filters.values)
    return "; ".join(parts) or "all rows"


def _name_values(dataset: Dataset, values: dict[str, tuple[str, ...]]) -> list[str]:
    """Name the chosen values. These texts may be sent to a model.

    The toolbar can filter by any column, such as a customer name. Only products,
    categories and countries are named; for other columns the number has to do.
    """
    roles = dataset.roles
    public = {roles.product, roles.category, roles.country} - {roles.customer}
    return [
        f"{column}: {', '.join(chosen) if column in public else f'{len(chosen)} chosen'}"
        for column, chosen in values.items() if chosen
    ]  # fmt: skip


def _get_context(dataset: Dataset) -> tuple[pd.DataFrame, date, str]:
    """Return the history for estimates: the toolbar values, and all dates up to its end."""
    filters = kpis.Filters(values=dataset.values)
    data = dataset.data[kpis.get_filter_mask(dataset.df, filters)]
    end = dataset.span[1]
    if dataset.period:
        end = min(end, dataset.period[1])
    chosen = "; ".join(_name_values(dataset, dataset.values))
    return data, end, f" ({chosen})" if chosen else ""


def _get_period_notes(filters: kpis.Filters, dataset: Dataset) -> tuple[str, ...]:
    """Say when a period is only partly covered by the data."""
    span = dataset.span
    if not span or not (filters.start or filters.end):
        return ()
    too_early = filters.start and filters.start < span[0]
    too_late = filters.end and filters.end > span[1]
    if too_early or too_late:
        return (f"The period is not fully covered: the data runs from {span[0]} to {span[1]}.",)
    return ()


# --------------------------------------------------------------------------
# The tools
# --------------------------------------------------------------------------


def describe_dataset(dataset: Dataset, arguments: dict[str, Any]) -> ToolResult:
    available, missing = [], {}
    for kpi, name in KPI_NAMES.items():
        reason = kpis.get_missing_requirement(dataset.roles, kpi)
        if reason or business.calculate(dataset.data, dataset.roles, kpi) is None:
            missing[name] = reason or "No values."
        else:
            available.append(kpi)
    values: dict[str, Any] = {
        "rows": len(dataset.df), "currency": dataset.currency or "unknown",
        "available_kpis": available, "not_available": missing,
    }  # fmt: skip
    if dataset.span:
        values["first_date"], values["last_date"] = map(str, dataset.span)
    for dimension in ("category", "country", "product"):
        column = getattr(dataset.roles, dimension)
        if column:
            options = kpis.get_filter_options(dataset.df[column])
            values[f"{dimension}_count"] = len(options)
            if len(options) <= 50:
                values[f"{dimension}_values"] = [o[:MAX_LABEL_LENGTH] for o in options]
    if active := describe_filters(dataset):
        values["active_filters"] = active  # The counts describe the complete dataset.
    return ToolResult(
        "describe_dataset", {}, "What the dataset contains", "Column roles and counts", values
    )


def get_kpis(dataset: Dataset, arguments: dict[str, Any]) -> ToolResult:
    selected, filters = _select(dataset, arguments)
    if not len(selected):
        raise ToolError(f"There are no rows for {_describe(filters, dataset)}.")
    values = {}
    for kpi in KPI_NAMES:
        value = business.calculate(selected, dataset.roles, kpi)
        if value is not None:
            values[kpi] = _to_json(value)
    return ToolResult(
        "get_kpis", arguments, f"Key figures ({_describe(filters, dataset)})",
        "Each figure is calculated over the selected rows; returns reduce revenue",
        values, notes=_get_period_notes(filters, dataset),
    )  # fmt: skip


def compare_periods(dataset: Dataset, arguments: dict[str, Any]) -> ToolResult:
    selected, filters = _select(dataset, arguments)
    if not (filters.start and filters.end):
        raise ToolError("A comparison needs a start and an end date.")
    mode = _read_choice(arguments.get("compare_with"), ("previous", "last_year"), "compare_with")
    kpi = _check_kpi(dataset, arguments.get("kpi"))
    # An unfinished period is compared with the same number of days.
    end = min(filters.end, dataset.span[1])
    notes = list(_get_period_notes(filters, dataset))
    earlier_dates = kpis.get_previous_period(filters.start, filters.end, mode)
    if end < filters.end and end >= filters.start:
        shift = (filters.start - earlier_dates[0]).days
        cut = min(earlier_dates[1], date.fromordinal(end.toordinal() - shift))
        earlier_dates = (earlier_dates[0], cut)
        notes.append("Only the same number of days of the earlier period is used.")
    if earlier_dates[0] < dataset.span[0]:
        raise ToolError(
            f"The earlier period starts on {earlier_dates[0]}, but the data starts on "
            f"{dataset.span[0]}, so a fair comparison is not possible."
        )
    earlier_filters = kpis.Filters(*earlier_dates, filters.values)
    earlier = dataset.data[kpis.get_filter_mask(dataset.df, earlier_filters, dataset.roles.date)]
    now = business.calculate(selected, dataset.roles, kpi)
    before = business.calculate(earlier, dataset.roles, kpi)
    change = kpis.compare(now, before)
    if change is None:
        raise ToolError("One of the two periods has no value.")
    values: dict[str, Any] = {
        "kpi": kpi, "current": _to_json(now), "earlier": _to_json(before),
        "change": _to_json(change.absolute), "change_percent": _to_json(change.percent),
        "earlier_period": f"{earlier_dates[0]} to {earlier_dates[1]}",
    }  # fmt: skip
    if kpi == "revenue":
        drivers = business.explain_revenue_change(selected, earlier)
        if drivers:
            values["change_from_number_of_orders"] = _to_json(drivers.from_orders)
            values["change_from_average_order_value"] = _to_json(drivers.from_order_value)
    table = None
    column = dataset.roles.product or dataset.roles.category or dataset.roles.country
    if column and kpis.is_total(kpi) and kpi not in ("orders", "customers"):
        table = business.compare_items(selected, earlier, dataset.df[column], kpi)
        # The items that moved most in the direction of the total come first.
        table = table.sort_values("change", ascending=change.absolute < 0, ignore_index=True)
        table = table.head(10)
    return ToolResult(
        "compare_periods", arguments,
        f"{KPI_NAMES[kpi]}: {_describe(filters, dataset)} compared with "
        f"{earlier_dates[0]} to {earlier_dates[1]}",
        "Same formula for both periods. Revenue changes are split into the number of "
        "orders and the average order value",
        values, table, ("bar", "change", "item") if table is not None else None,
        tuple(notes),
    )  # fmt: skip


def rank_items(dataset: Dataset, arguments: dict[str, Any]) -> ToolResult:
    dimension = _read_choice(arguments.get("dimension"), DIMENSIONS, "dimension")
    column = _get_column(dataset, dimension)
    # "Which country is the strongest" has no useful answer within one country.
    selected, filters = _select(dataset, arguments, ignored=column)
    kpi = _check_kpi(dataset, arguments.get("kpi"))
    limit = _read_limit(arguments.get("limit"))
    order = _read_choice(arguments.get("order"), ("highest", "lowest"), "order")
    table = kpis.calculate_breakdown(selected, kpi, dataset.df[column])
    notes = list(_get_period_notes(filters, dataset))
    if dataset.values.get(column) and not filters.values.get(column):
        notes.append(
            f"The filter on {column} is not used here, because its values are compared."
        )
    if dimension == "customer":
        known = table["category"] != "(missing)"
        if (~known).any():
            notes.append("Rows without a customer are left out of the ranking.")
        table = table[known]
    if table.empty:
        raise ToolError(f"There are no rows for {_describe(filters, dataset)}.")
    positive = table["value"].clip(lower=0).sum()
    if kpi in ("revenue", "gross_revenue", "units_sold", "cost") and positive > 0:
        table["share"] = table["value"].clip(lower=0) / positive
        notes.append("Shares are of all items with a positive value.")
    if order == "lowest":
        table = table.iloc[::-1]
    count = len(table)
    table = table.head(limit).reset_index(drop=True).rename(columns={"category": dimension})
    return ToolResult(
        "rank_items", arguments,
        f"{KPI_NAMES[kpi]} by {column}, {order} first ({_describe(filters, dataset)})",
        f"{KPI_NAMES[kpi]} calculated for each value of {column}",
        {"items_in_total": count}, table, ("bar", "value", dimension), tuple(notes),
        hidden_column="customer" if dimension == "customer" else None,
    )  # fmt: skip


def get_trend(dataset: Dataset, arguments: dict[str, Any]) -> ToolResult:
    selected, filters = _select(dataset, arguments)
    kpi = _check_kpi(dataset, arguments.get("kpi"))
    step = _read_choice(arguments.get("step"), ("day", "month", "quarter", "year"), "step")
    if dataset.span is None:
        raise ToolError("This dataset has no date column, so trends are not available.")
    start = max(filters.start or dataset.span[0], dataset.span[0])
    end = min(filters.end or dataset.span[1], dataset.span[1])
    if start > end or not len(selected):
        raise ToolError(f"There are no rows for {_describe(filters, dataset)}.")
    if kpis.count_periods(start, end, step) > 400:
        raise ToolError("That is more than 400 points. Choose a longer step.")
    table = kpis.calculate_trend(selected, kpi, step, start, end)
    notes = list(_get_period_notes(filters, dataset))
    if not table["is_complete"].all():
        notes.append("Periods with is_complete = false are only partly covered.")
    values: dict[str, Any] = {}
    complete = table[table["is_complete"]].dropna(subset=["value"])
    if len(complete):
        best = complete.loc[complete["value"].idxmax()]
        worst = complete.loc[complete["value"].idxmin()]
        values = {
            "highest_period": _to_json(best["period"]), "highest": _to_json(best["value"]),
            "lowest_period": _to_json(worst["period"]), "lowest": _to_json(worst["value"]),
        }  # fmt: skip
    return ToolResult(
        "get_trend", arguments, f"{KPI_NAMES[kpi]} per {step} ({_describe(filters, dataset)})",
        f"{KPI_NAMES[kpi]} calculated for every {step}", values, table,
        ("line", "period", "value"), tuple(notes),
    )  # fmt: skip


def get_customer_segments(dataset: Dataset, arguments: dict[str, Any]) -> ToolResult:
    column = _get_column(dataset, "customer")
    selected, filters = _select(dataset, arguments)
    table = customers.build_customer_table(selected, dataset.df[column])
    scored = customers.score_rfm(table)
    if scored.empty:
        raise ToolError(
            "Customer segments need dates, revenue and at least "
            f"{customers.MIN_CUSTOMERS_FOR_RFM} customers with a purchase."
        )
    summary = customers.summarise_segments(scored)
    summary.insert(1, "meaning", summary["segment"].map(customers.SEGMENTS))
    return ToolResult(
        "get_customer_segments", arguments,
        f"Customer segments ({_describe(filters, dataset)})",
        "RFM: fifths of recency, frequency and spending, compared with the other customers",
        {"customers": len(scored)}, summary, ("bar", "customers", "segment"),
        _get_period_notes(filters, dataset),
    )  # fmt: skip


def get_findings(dataset: Dataset, arguments: dict[str, Any]) -> ToolResult:
    """Risks, opportunities and facts of the toolbar period, or of all data.

    A change in revenue compares the toolbar period, or else the last full month, with
    the period before.
    """
    selected, filters = _select(dataset, {})
    if not len(selected):
        raise ToolError(f"There are no rows for {_describe(filters, dataset)}.")
    earlier = None
    data, period = selected, "all data"
    span = dataset.span
    mode = dataset.comparison if dataset.period else "previous"
    if span and (chosen := dataset.period or kpis.get_preset_range("last_month", *span)):
        before = kpis.get_previous_period(*chosen, mode)
        if before[0] >= span[0]:
            in_range = lambda dates: dataset.data[  # noqa: E731
                kpis.get_filter_mask(
                    dataset.df, kpis.Filters(*dates, filters.values), dataset.roles.date
                )
            ]
            earlier, data = in_range(before), in_range(chosen)
            period = f"{chosen[0]} to {chosen[1]} compared with {before[0]} to {before[1]}"
    found = []
    if earlier is not None:
        recent = insights.find_insights(dataset.df, data, dataset.roles, dataset.currency, earlier)
        found = [i for i in recent if i.title in ("Revenue fell", "Revenue grew")]
    found += insights.find_insights(dataset.df, selected, dataset.roles, dataset.currency)
    if not found:
        raise ToolError("There is not enough information for findings in this dataset.")
    order = {"risk": 0, "opportunity": 1, "fact": 2}
    found.sort(key=lambda i: order[i.kind])
    table = pd.DataFrame(
        [{"kind": i.kind, "title": i.title, "finding": i.text, "suggestion": i.action,
          "calculation": i.calculation} for i in found]
    )  # fmt: skip
    return ToolResult(
        "get_findings", {}, f"Findings ({_describe(filters, dataset)})",
        "Fixed rules applied to calculated figures. Suggestions are ideas, not facts",
        {"revenue_change_period": period}, table, text_limit=1_000,
    )  # fmt: skip


def get_forecast(dataset: Dataset, arguments: dict[str, Any]) -> ToolResult:
    kpi = _read_choice(arguments.get("kpi"), FORECAST_KPIS, "kpi")
    _check_kpi(dataset, kpi)
    step = _read_choice(arguments.get("step"), ("day", "week", "month"), "step")
    ahead = arguments.get("periods_ahead")
    if isinstance(ahead, bool) or not isinstance(ahead, int):
        raise ToolError("periods_ahead must be a whole number.")
    if dataset.span is None:
        raise ToolError("This dataset has no date column, so forecasts are not available.")
    data, end, chosen = _get_context(dataset)
    history, notes = forecasting.get_history(data, kpi, step, dataset.span[0], end)
    try:
        forecast = forecasting.make_forecast(history, step, ahead)
    except forecasting.ForecastError as error:
        raise ToolError(str(error)) from error
    test = forecast.final_test
    values = {"method": forecast.method, "total_forecast": _to_json(forecast.future["forecast"].sum()),
              "average_error_in_test": _to_json(test.mae),
              "average_error_percent": _to_json(test.mape)}  # fmt: skip
    return ToolResult(
        "get_forecast", arguments,
        f"Estimate of {KPI_NAMES[kpi].lower()} for the next {ahead} {step}s{chosen}",
        f"Method: {forecast.method.lower()}. {forecast.reason} The range covers about 80% of cases",
        values, forecast.future, ("line", "period", "forecast"),
        ("These are estimates based on past values only.",
         f"The past values run from {dataset.span[0]} to {end}.", *notes, *forecast.notes),
    )  # fmt: skip


def get_unusual_periods(dataset: Dataset, arguments: dict[str, Any]) -> ToolResult:
    kpi = _read_choice(arguments.get("kpi"), FORECAST_KPIS, "kpi")
    _check_kpi(dataset, kpi)
    step = _read_choice(arguments.get("step"), ("day", "week", "month"), "step")
    if dataset.span is None:
        raise ToolError("This dataset has no date column, so periods are not available.")
    data, end, chosen = _get_context(dataset)
    history, notes = forecasting.get_history(data, kpi, step, dataset.span[0], end)
    # What is usual comes from the whole past, but only the toolbar period is reported.
    found = anomalies.find_unusual_periods(history, step)
    if dataset.period:
        start = pd.Timestamp(dataset.period[0])
        found = found[found["period"] >= start].reset_index(drop=True)
        history = history[history["period"] >= start]
        chosen += f" from {dataset.period[0]} to {end}"
    return ToolResult(
        "get_unusual_periods", arguments,
        f"Unusual {step}s of {KPI_NAMES[kpi].lower()}{chosen}",
        "Compared with the median of the periods around it (robust z-score above 3.5)",
        {"found": len(found), "checked": len(history)},
        found.drop(columns=["score"]) if len(found) else None, None, tuple(notes),
        text_limit=300,
    )  # fmt: skip


# --------------------------------------------------------------------------
# Descriptions for the model
# --------------------------------------------------------------------------

_DATE = {"type": ["string", "null"], "description": "ISO date (YYYY-MM-DD). Null for both start and end uses the period "
         "chosen in the app, or all data"}
_FILTERS = {
    "type": ["array", "null"],
    "description": "Only rows with these exact values. They replace the app's filter on the "
    "same dimension; its other filters stay active",
    "items": {
        "type": "object",
        "properties": {
            "dimension": {"type": "string", "enum": ["product", "category", "country"]},
            "values": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["dimension", "values"],
        "additionalProperties": False,
    },
}
_KPI = {"type": "string", "enum": list(KPI_NAMES)}
_PERIOD = {"start": _DATE, "end": _DATE, "filters": _FILTERS}


@dataclass(frozen=True)
class Tool:
    description: str
    properties: dict[str, Any]
    run: Callable[[Dataset, dict[str, Any]], ToolResult]


TOOLS: dict[str, Tool] = {
    "describe_dataset": Tool(
        "Which KPIs, dates, categories and countries the dataset has. Call this first "
        "when the question depends on what is available or on relative dates.",
        {}, describe_dataset,
    ),
    "get_kpis": Tool(
        "All available key figures for one period and optional filters.", _PERIOD, get_kpis
    ),
    "compare_periods": Tool(
        "Compare one KPI with an earlier period, and explain a revenue change by orders, "
        "order value and the items that moved most. Use it for 'why did ... change'.",
        {**_PERIOD, "kpi": _KPI,
         "compare_with": {"type": "string", "enum": ["previous", "last_year"]}},
        compare_periods,
    ),
    "rank_items": Tool(
        "Rank products, categories, countries or customers by one KPI. Customers are "
        "returned as aliases (Customer 1, Customer 2); the user sees the real IDs.",
        {**_PERIOD, "dimension": {"type": "string", "enum": list(DIMENSIONS)}, "kpi": _KPI,
         "order": {"type": "string", "enum": ["highest", "lowest"]},
         "limit": {"type": "integer", "description": f"1 to {MAX_ROWS}"}},
        rank_items,
    ),
    "get_trend": Tool(
        "One KPI per day, month, quarter or year.",
        {**_PERIOD, "kpi": _KPI,
         "step": {"type": "string", "enum": ["day", "month", "quarter", "year"]}},
        get_trend,
    ),
    "get_customer_segments": Tool(
        "RFM customer segments, such as Champions and At risk.", _PERIOD,
        get_customer_segments,
    ),
    "get_forecast": Tool(
        "Estimate one KPI for the coming periods, with a range and the error of the method "
        "on past data. Always call the result an estimate.",
        {"kpi": {"type": "string", "enum": list(FORECAST_KPIS)},
         "step": {"type": "string", "enum": ["day", "week", "month"]},
         "periods_ahead": {"type": "integer", "description": "1 to 12"}},
        get_forecast,
    ),
    "get_unusual_periods": Tool(
        "Spikes and drops of one KPI, with the usual value and a reason for each.",
        {"kpi": {"type": "string", "enum": list(FORECAST_KPIS)},
         "step": {"type": "string", "enum": ["day", "week", "month"]}},
        get_unusual_periods,
    ),
    "get_findings": Tool(
        "Risks, opportunities and facts found by fixed rules. Use it for questions about "
        "risks, priorities and recommendations.", {}, get_findings,
    ),
}  # fmt: skip


def describe_filters(dataset: Dataset) -> str:
    """Return the active toolbar filters in words, or '' when there are none."""
    if not dataset.period and not any(dataset.values.values()):
        return ""
    return _describe(
        kpis.Filters(*(dataset.period or (None, None)), dataset.values), dataset
    )


def get_tool_definitions() -> list[dict[str, Any]]:
    """Return the tools in the format of the Claude API."""
    return [
        {
            "name": name,
            "description": tool.description,
            "strict": True,
            "input_schema": {
                "type": "object",
                "properties": tool.properties,
                "required": list(tool.properties),
                "additionalProperties": False,
            },
        }
        for name, tool in TOOLS.items()
    ]


def run_tool(dataset: Dataset, name: str, arguments: Any) -> ToolResult:
    """Check a request and calculate the result.

    Raises:
        ToolError: If the tool, an argument or the needed data is not available.
    """
    if name not in TOOLS:
        raise ToolError(f"Unknown calculation: {name}.")
    if not isinstance(arguments, dict):
        raise ToolError("The arguments must be an object.")
    unknown = set(arguments) - set(TOOLS[name].properties)
    if unknown:
        raise ToolError(f"Unknown arguments: {', '.join(sorted(map(str, unknown)))}.")
    return TOOLS[name].run(dataset, arguments)
