"""Build an executive report. PDF, Excel and the page all show this same content.

Every number comes from the tested modules, and every block says how it was calculated
and whether it is actual or estimated.
"""

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date

import pandas as pd

from src import anomalies, business, customers, forecasting, insights, kpis
from src.ai_offline import format_kpi
from src.ai_tools import KPI_NAMES
from src.column_roles import ColumnRoles

SECTIONS: dict[str, str] = {
    "kpis": "Key figures",
    "sales": "Sales over time",
    "finance": "Finance",
    "products": "Products",
    "markets": "Markets",
    "customers": "Customers",
    "forecast": "Forecast",
    "unusual": "Unusual values",
    "findings": "Risks, opportunities and suggestions",
}
CALCULATIONS: dict[str, str] = {
    "revenue": "Sum of all amounts; returns reduce it",
    "gross_revenue": "Sum of the positive amounts, before returns",
    "returns_value": "Sum of the negative amounts",
    "orders": "Different order IDs, without orders that have a negative total",
    "average_order_value": "Revenue with an order ID / orders",
    "customers": "Different customer IDs; blanks are ignored",
    "units_sold": "Sum of the quantities; returns reduce it",
    "cost": "Sum of the costs, or quantity x unit cost",
    "gross_profit": "Revenue - cost, over rows that have both",
    "gross_margin": "Gross profit / revenue of the same rows",
}
FINANCE_KPIS = ("revenue", "cost", "gross_profit", "gross_margin")


@dataclass(frozen=True)
class ReportInput:
    """What the report is about. 'selected' and 'earlier' are rows of 'data'."""

    source_name: str
    df: pd.DataFrame
    selected: pd.DataFrame
    roles: ColumnRoles
    currency: str | None = None
    dates: tuple[date, date] | None = None
    earlier: pd.DataFrame | None = None
    earlier_dates: tuple[date, date] | None = None
    # The same filters without the dates. The forecast learns from all of it up to the end
    # of the chosen period; None means that only the selected rows are known.
    all_dates: pd.DataFrame | None = None
    filters: str = ""  # In words
    changes: tuple[str, ...] = ()  # Conversions and cleaning, in words


@dataclass(frozen=True)
class Metric:
    name: str
    text: str
    value: float
    change: str  # Empty without a comparison
    calculation: str


@dataclass(frozen=True)
class Table:
    title: str
    data: pd.DataFrame  # The columns already have the names to show.
    formats: dict[str, str]  # Column -> money, number, percent or date; others are text.
    calculation: str
    status: str = "Actual"


@dataclass(frozen=True)
class Chart:
    title: str
    kind: str  # "line" or "bar"
    data: pd.DataFrame  # label, value and for estimates also low, high, is_estimate
    unit: str = ""


@dataclass
class Section:
    key: str
    title: str
    paragraphs: list[str] = field(default_factory=list)
    metrics: list[Metric] = field(default_factory=list)
    charts: list[Chart] = field(default_factory=list)
    tables: list[Table] = field(default_factory=list)


@dataclass(frozen=True)
class Report:
    title: str
    created: date
    facts: list[tuple[str, str]]  # Such as ("Period", "1 Jan 2025 to 31 Dec 2025")
    summary: list[str]
    sections: list[Section]
    left_out: list[str]  # Sections that the data does not support, with the reason


def build_report(
    source: ReportInput, title: str, sections: Iterable[str] = tuple(SECTIONS),
    created: date | None = None, periods_ahead: int = 3, show_customer_ids: bool = False,
) -> Report:
    """Calculate all chosen sections.

    Args:
        sections: Keys of SECTIONS, in any order.
        show_customer_ids: IDs are personal data, so they are left out unless asked for.
    """
    chosen = set(sections)
    builders = {
        "kpis": _build_kpis, "sales": _build_sales, "finance": _build_finance,
        "products": _build_products, "markets": _build_markets,
        "customers": lambda s: _build_customers(s, show_customer_ids),
        "forecast": lambda s: _build_forecast(s, periods_ahead),
        "unusual": _build_unusual, "findings": _build_findings,
    }  # fmt: skip
    built, left_out = [], []
    for key, name in SECTIONS.items():
        if key not in chosen:
            continue
        section = builders[key](source)
        if isinstance(section, str):
            left_out.append(f"{name}: {section}")
        else:
            built.append(section)
    facts = [("Data", source.source_name), ("Rows", f"{len(source.selected):,}")]
    if source.dates:
        facts.append(("Period", format_dates(source.dates)))
    if source.earlier_dates:
        facts.append(("Compared with", format_dates(source.earlier_dates)))
    if source.filters:
        facts.append(("Filters", source.filters))
    facts.append(("Currency", source.currency or "Not stated in the data"))
    facts.append(("Changes to the data", "; ".join(source.changes) or "None"))
    return Report(title, created or date.today(), facts, _summarise(source), built, left_out)


def format_dates(dates: tuple[date, date]) -> str:
    return " to ".join(f"{d.day} {d:%b %Y}" for d in dates)


def _summarise(source: ReportInput) -> list[str]:
    """Return the most important sentences. All are facts from the sections below."""
    lines = []
    values = {k: business.calculate(source.selected, source.roles, k)
              for k in ("revenue", "orders", "customers", "average_order_value", "gross_margin")}  # fmt: skip
    show = lambda k: format_kpi(values[k], k, source.currency)  # noqa: E731
    if values["revenue"] is not None:
        text = f"Net revenue was {show('revenue')}"
        if values["orders"]:
            text += f" from {show('orders')} orders"
        if values["average_order_value"] is not None:
            text += f", on average {show('average_order_value')} per order"
        lines.append(text + ".")
        if source.earlier is not None:
            before = business.calculate(source.earlier, source.roles, "revenue")
            change = kpis.compare(values["revenue"], before)
            if change and change.percent is not None:
                word = "more" if change.absolute >= 0 else "less"
                lines.append(
                    f"That is {abs(change.percent):.1f}% {word} than in the earlier period "
                    f"({format_kpi(before, 'revenue', source.currency)})."
                )
    if values["gross_margin"] is not None:
        lines.append(f"The gross margin was {show('gross_margin')}.")
    found = _find_insights(source)
    for kind, word in (("risk", "Main risk"), ("opportunity", "Main opportunity")):
        first = next((i for i in found if i.kind == kind), None)
        if first:
            lines.append(f"{word}: {first.text}")
    return lines or ["The data has no revenue, so only counts are reported."]


def _find_insights(source: ReportInput) -> list[insights.Insight]:
    return insights.find_insights(
        source.df, source.selected, source.roles, source.currency, source.earlier
    )


# --------------------------------------------------------------------------
# Sections. Each returns a Section, or the reason why it is not possible.
# --------------------------------------------------------------------------


def _build_metrics(source: ReportInput, names: Iterable[str]) -> list[Metric]:
    metrics = []
    for kpi in names:
        value = business.calculate(source.selected, source.roles, kpi)
        if value is None:
            continue
        text = ""
        if source.earlier is not None:
            before = business.calculate(source.earlier, source.roles, kpi)
            change = kpis.compare(value, before)
            if change and kpi == "gross_margin":
                text = f"{change.absolute * 100:+.1f} points"
            elif change and change.percent is not None:
                text = f"{change.percent:+.1f}%"
        metrics.append(
            Metric(KPI_NAMES[kpi], format_kpi(value, kpi, source.currency), value, text,
                   CALCULATIONS[kpi])
        )  # fmt: skip
    return metrics


def _build_kpis(source: ReportInput) -> Section | str:
    metrics = _build_metrics(source, [k for k in CALCULATIONS if k not in FINANCE_KPIS[1:]])
    if not metrics:
        return "no revenue, order, customer or quantity column was found."
    return Section("kpis", SECTIONS["kpis"], metrics=metrics)


def _choose_grain(dates: tuple[date, date]) -> kpis.Grain:
    days = (dates[1] - dates[0]).days
    return "month" if days > 120 else "week" if days > 35 else "day"


def _build_sales(source: ReportInput) -> Section | str:
    if not source.dates or "amount" not in source.selected:
        return "this needs dates and revenue."
    grain = _choose_grain(source.dates)
    trend = kpis.calculate_trend(source.selected, "revenue", grain, *source.dates)
    orders = None
    if "order" in source.selected:
        orders = kpis.calculate_trend(source.selected, "orders", grain, *source.dates)["value"]
    table = pd.DataFrame({"Start": trend["period"], "Net revenue": trend["value"]})
    formats = {"Start": "date", "Net revenue": "money"}
    if orders is not None:
        table["Orders"], formats["Orders"] = orders, "number"
    table["Complete"] = trend["is_complete"].map({True: "Yes", False: "Partly"})
    section = Section("sales", SECTIONS["sales"])
    complete = trend[trend["is_complete"]].dropna(subset=["value"])
    if len(complete) > 1:
        best, worst = (complete.loc[complete["value"].agg(f)] for f in ("idxmax", "idxmin"))
        show = lambda row: (f"{row['period'].day} {row['period']:%b %Y} "  # noqa: E731
                            f"({format_kpi(row['value'], 'revenue', source.currency)})")  # fmt: skip
        section.paragraphs.append(
            f"The strongest complete {grain} started on {show(best)}, the weakest on {show(worst)}."
        )
    partial = int((~trend["is_complete"]).sum())
    if partial and len(complete) > 1:
        # Part of a month would look like a collapse of the sales.
        section.paragraphs.append(
            f"The chart leaves out {partial} {grain}{'s' if partial > 1 else ''} that the data "
            "only partly covers. The table marks them."
        )
        trend = complete
    chart = trend.rename(columns={"period": "label"})[["label", "value"]]
    section.charts.append(Chart(f"Net revenue per {grain}", "line", chart, source.currency or ""))
    section.tables.append(Table(f"Per {grain}", table, formats, CALCULATIONS["revenue"]))
    return section


def _build_finance(source: ReportInput) -> Section | str:
    metrics = _build_metrics(source, FINANCE_KPIS)
    if not any(m.name == KPI_NAMES["cost"] for m in metrics):
        return "the data has no costs, so profit and margin are unknown."
    section = Section("finance", SECTIONS["finance"], metrics=metrics)
    has_cost = source.selected["cost"].notna().mean()
    if has_cost < 1:
        section.paragraphs.append(f"{1 - has_cost:.1%} of the rows have no cost and are left out of profit.")
    section.paragraphs.append(
        "Gross profit covers product costs only. Rent, salaries, taxes and other expenses "
        "are not in the data."
    )
    return section


def _build_items(source: ReportInput, key: str, column: str | None) -> Section | str:
    if not column or "amount" not in source.selected:
        return "this needs revenue and a column with the names."
    items = business.rank_items(source.selected, source.df[column])
    names = {"item": column, "revenue": "Net revenue", "share": "Share", "units": "Units",
             "orders": "Orders", "return_rate": "Return rate"}  # fmt: skip
    kept = {
        c: n for c, n in names.items() if c in items and (c == "item" or items[c].notna().any())
    }
    table = items[list(kept)].rename(columns=kept)
    formats = {"Net revenue": "money", "Share": "percent", "Units": "number", "Orders": "number",
               "Return rate": "percent"}  # fmt: skip
    section = Section(key, SECTIONS[key])
    spread = business.measure_concentration(items["revenue"])
    if spread and spread.items > 1:
        section.paragraphs.append(
            f"{spread.items_for_80_percent:,} of {spread.items:,} bring in 80% of the revenue."
        )
    top = items.head(10).rename(columns={"item": "label", "revenue": "value"})[["label", "value"]]
    section.charts.append(Chart(f"Net revenue by {column}, top {len(top)}", "bar", top, source.currency or ""))
    section.tables.append(
        Table(f"By {column}", table, {k: v for k, v in formats.items() if k in table},
              "Ranked by net revenue. Shares are of all positive revenue")
    )  # fmt: skip
    return section


def _build_products(source: ReportInput) -> Section | str:
    return _build_items(source, "products", source.roles.product or source.roles.category)


def _build_markets(source: ReportInput) -> Section | str:
    return _build_items(source, "markets", source.roles.country)


def _build_customers(source: ReportInput, show_ids: bool) -> Section | str:
    column = source.roles.customer
    if not column or "amount" not in source.selected:
        return "this needs revenue and customer IDs."
    table = customers.build_customer_table(source.selected, source.df[column])
    if table.empty or "revenue" not in table:
        return "no row has a customer ID."
    section = Section("customers", SECTIONS["customers"])
    coverage = customers.get_customer_coverage(source.selected)
    if coverage.revenue_share is not None and coverage.revenue_share < 1:
        section.paragraphs.append(
            f"Rows with a customer ID cover {coverage.revenue_share:.1%} of gross revenue; "
            "this section only describes those."
        )
    spread = business.measure_concentration(table["revenue"])
    if spread and spread.items > 10:
        section.paragraphs.append(
            f"The 10 largest of {spread.items:,} customers bring in {spread.top_10_share:.1%}."
        )
    scored = customers.score_rfm(table)
    if not scored.empty:
        summary = customers.summarise_segments(scored)
        shown = pd.DataFrame(
            {"Segment": summary["segment"], "Customers": summary["customers"],
             "Net revenue": summary["revenue"], "Share": summary["revenue_share"],
             "Meaning": summary["segment"].map(customers.SEGMENTS)}
        )  # fmt: skip
        section.tables.append(
            Table("Customer segments", shown,
                  {"Customers": "number", "Net revenue": "money", "Share": "percent"},
                  "RFM: fifths of recency, frequency and spending")
        )  # fmt: skip
    if show_ids:
        top = table.sort_values("revenue", ascending=False).head(20)
        shown = pd.DataFrame({column: top["customer"].astype("str"), "Net revenue": top["revenue"],
                              "Orders": top["orders"]})  # fmt: skip
        section.tables.append(
            Table("Largest customers", shown.reset_index(drop=True),
                  {"Net revenue": "money", "Orders": "number"}, CALCULATIONS["revenue"])
        )  # fmt: skip
    return section


def _build_forecast(source: ReportInput, ahead: int) -> Section | str:
    if not source.dates or "amount" not in source.selected:
        return "this needs dates and revenue."
    data, dates = source.selected, source.dates
    if source.all_dates is not None:
        data = source.all_dates
        dates = (kpis.get_date_span(data["date"])[0], dates[1])
    problem = ""
    for grain in ("month", "week", "day"):
        history, notes = forecasting.get_history(data, "revenue", grain, *dates)
        try:
            forecast = forecasting.make_forecast(history, grain, ahead)
            break
        except forecasting.ForecastError as error:
            problem = problem or str(error)
    else:
        return problem
    show = lambda value: format_kpi(value, "revenue", source.currency)  # noqa: E731
    test = forecast.final_test
    percent = f" ({test.mape:.0f}%)" if test.mape is not None else ""
    section = Section("forecast", SECTIONS["forecast"])
    section.paragraphs += [
        f"ESTIMATE: {show(forecast.future['forecast'].sum())} net revenue in the next {ahead} "
        f"{grain}s. It only continues patterns of the past, using data from "
        f"{format_dates(dates)}.",
        f"Method: {forecast.method.lower()}. {forecast.reason}",
        f"In a test on the newest {test.tests} {grain}s, it was off by {show(test.mae)}{percent} "
        f"per {grain} on average.",
        *notes, *forecast.notes,
    ]  # fmt: skip
    past = history.rename(columns={"period": "label"}).assign(is_estimate=False).tail(60)
    future = forecast.future.rename(columns={"period": "label", "forecast": "value"})
    chart = pd.concat([past, future.assign(is_estimate=True)], ignore_index=True)
    section.charts.append(Chart(f"Net revenue per {grain}, actual and estimated", "line", chart,
                                source.currency or ""))  # fmt: skip
    table = forecast.future.set_axis(["Start", "Estimate", "Low", "High"], axis=1)
    section.tables.append(
        Table(f"Next {ahead} {grain}s", table,
              {"Start": "date", "Estimate": "money", "Low": "money", "High": "money"},
              "Low and high cover about 80% of cases, based on past errors", "Estimated")
    )  # fmt: skip
    return section


def _build_unusual(source: ReportInput) -> Section | str:
    if not source.dates or "amount" not in source.selected:
        return "this needs dates and revenue."
    section = Section("unusual", SECTIONS["unusual"])
    history, _ = forecasting.get_history(source.selected, "revenue", "day", *source.dates)
    found = anomalies.find_unusual_periods(history, "day")
    section.paragraphs.append(
        f"{len(found)} of {len(history)} days differ strongly from the same weekdays around "
        "them. Each is a reason to look, not proof of a mistake."
    )
    if len(found):
        table = found[["period", "kind", "value", "expected", "reason"]].set_axis(
            ["Day", "Kind", "Net revenue", "Usual", "Why"], axis=1
        )
        section.tables.append(
            Table("Unusual days", table, {"Day": "date", "Net revenue": "money", "Usual": "money"},
                  "Robust z-score above 3.5 and at least 25% different")
        )  # fmt: skip
    return section


def _build_findings(source: ReportInput) -> Section | str:
    found = _find_insights(source)
    if not found:
        return "the rules found nothing to report."
    table = pd.DataFrame(
        {"Kind": [i.kind.capitalize() for i in found], "Finding": [i.text for i in found],
         "Suggestion": [i.action for i in found]}
    )  # fmt: skip
    section = Section("findings", SECTIONS["findings"])
    section.paragraphs.append(
        "Findings are facts from fixed rules. Suggestions are ideas to discuss; the data does "
        "not prove that they will work."
    )
    section.tables.append(Table("Findings", table, {}, "Rules applied to the figures of this report"))
    return section


def format_value(value: object, kind: str) -> str:
    """Return a table value as text, for the PDF and the page."""
    if value is None or pd.isna(value):
        return "-"
    if kind == "date":
        return f"{value.day} {value:%b %Y}"
    if kind == "percent":
        return f"{value:.1%}".replace("-0.0%", "0.0%")
    if kind == "money":
        return insights.format_money(value, None)
    return f"{value:,.0f}" if kind == "number" else str(value)
