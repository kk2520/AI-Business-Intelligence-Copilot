"""Answer common business questions without any AI service.

Fixed rules recognise the question, choose an approved calculation and put the result
into a sentence. When the rules are not sure, they say so instead of guessing.
"""

import calendar
import re
from datetime import date

import pandas as pd

from src import kpis
from src.ai_tools import FORECAST_KPIS, KPI_NAMES, MONEY_KPIS, Dataset, ToolError, ToolResult, run_tool
from src.insights import format_money

EXAMPLES = (
    "What was our total revenue last year?",
    "Which products generated the most revenue?",
    "Why did sales decrease this month?",
    "Which country contributes the most revenue?",
    "Who are our highest-value customers?",
    "Compare this month with the previous month.",
    "What are the top three business risks in this dataset?",
    "What should the business focus on next month?",
    "What revenue can we expect in the next 3 months?",
    "Were there unusual days?",
)
# The first match wins, so the more specific names come first.
KPI_WORDS = [
    ("average_order_value", r"average order|order value|\baov\b|basket"),
    ("gross_margin", r"margin"),
    ("gross_profit", r"profit"),
    ("returns_value", r"returns?\b|returned|refund|cancell?"),
    ("gross_revenue", r"gross (revenue|sales)"),
    ("revenue", r"revenue|sales|turnover|income|selling|sold the most|contribut"),
    ("units_sold", r"units|quantity|items sold|pieces"),
    ("cost", r"\bcosts?\b|expenses?"),
    ("customers", r"how many customers|number of customers|customer count"),
    ("orders", r"\borders?\b|transactions|invoices"),
]
RANKING_WORDS = (
    r"\btop\b|most|highest|best|largest|biggest|worst|lowest|least|weakest|which|who|"
    r"\bby\b|\bper\b|rank"
)
LOWEST_WORDS = r"worst|lowest|least|weakest|bottom"
_DIMENSION_WORDS = [
    ("customer", r"customers?|clients?|buyers?"),
    ("country", r"country|countries|markets?|regions?"),
    ("category", r"categor(y|ies)|departments?"),
    ("product", r"products?|items?\b|articles?"),
]
_NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10,
}  # fmt: skip
# Real data can hold a product called "show" or "sold". In a question, these words are
# far more likely to be ordinary language than a name.
_QUESTION_WORDS = set(
    "show list give tell find found get compare total sum average mean count number value "
    "values sales sale sold sell revenue profit margin cost costs price order orders return "
    "returns returned refund customer customers client product products item items category "
    "country countries market markets region unit units quantity amount top best worst most "
    "least highest lowest day daily month monthly quarter quarterly year yearly annual last "
    "this next previous past first new old all any each every per the and for with from what "
    "which who why how did does was were has have our trend change missing unknown other "
    "none test check data report damaged damages lost broken wrong mixed sample samples "
    "increase decrease growth fall drop rise".split()
)
_MONTHS = {name.lower(): n for n, name in enumerate(calendar.month_name) if name}
# Words that point to a period, whether or not find_period() can read it.
_PERIOD_WORDS = (
    r"\b(today|yesterday|weeks?|weekly|weekends?|since|until|between|before|after|"
    r"(this|current|last|past|previous|next) (\d+ )?(day|month|quarter|year)s?|"
    rf"(19|20)\d\d|(in|during|for|of) ({'|'.join(_MONTHS)}))\b"
)


class NotUnderstood(Exception):
    """The rules do not recognise the question. The message explains what to do."""


def answer_offline(dataset: Dataset, question: str) -> tuple[str, list[ToolResult], list[str]]:
    """Answer a question; see _answer(). Notes of the calculations become assumptions."""
    text, results, assumptions = _answer(dataset, question)
    return text, results, assumptions + [note for r in results for note in r.notes]


def _answer(dataset: Dataset, question: str) -> tuple[str, list[ToolResult], list[str]]:
    """Return the answer, the calculations behind it and the assumptions made.

    Raises:
        NotUnderstood: If no rule fits.
        ToolError: If the dataset cannot answer the question.
    """
    text = " ".join(question.lower().split())
    assumptions: list[str] = []
    if re.search(r"\brisks?\b|threat|worr|problem|focus|priorit|recommend|should (we|the)|"
                 r"opportunit|insight|finding", text):  # fmt: skip
        return _answer_findings(dataset, text)
    if re.search(r"segment|loyal|at[- ]risk|churn|win back|\brfm\b", text):
        return _answer_segments(dataset)

    if re.search(r"forecast|predict|estimate|expect|will (we|our|the)|next (month|week|\d+)", text):
        return _answer_forecast(dataset, text)
    if re.search(r"unusual|anomal|outlier|spike|strange|abnormal", text):
        return _answer_unusual(dataset, text)

    period, period_text = find_period(text, dataset.span)
    if period == (None, None) and dataset.period:
        start, end = dataset.period
        period_text = f"No period was named, so the period of the toolbar is used ({start} to {end})."
    if period_text:
        assumptions.append(period_text)
    filters = find_filters(text, get_label_options(dataset))
    if filters:
        named = "; ".join(f"{f['dimension']}: {', '.join(f['values'])}" for f in filters)
        assumptions.append(f"Only rows with {named}.")
    named_columns = {getattr(dataset.roles, f["dimension"]) for f in filters}
    for column, chosen in dataset.values.items():
        if chosen and column not in named_columns:
            assumptions.append(f"Filter of the toolbar: {column}: {', '.join(chosen)}.")
    arguments = {"start": period[0], "end": period[1], "filters": filters or None}

    kpi = next((k for k, words in KPI_WORDS if re.search(words, text)), None)
    dimension = find_dimension(text, filters)
    wants_ranking = re.search(RANKING_WORDS, text)
    if re.search(r"\bwhy\b|compar|versus|\bvs\b|change|"
                 r"(did|has|have).*(increase|decrease|grow|fall|drop|declin)", text):  # fmt: skip
        return _answer_comparison(dataset, text, arguments, kpi or "revenue", assumptions)
    if dimension and wants_ranking and kpi != "customers":
        if kpi is None:
            kpi = "revenue"
            assumptions.append("Ranked by net revenue, because no other measure was named.")
        return _answer_ranking(dataset, text, arguments, kpi, dimension, assumptions)
    if kpi and re.search(r"trend|over time|monthly|by month|per month|daily|quarterly|"
                         r"each (month|year|quarter)|yearly|per year|per quarter", text):  # fmt: skip
        return _answer_trend(dataset, text, arguments, kpi, assumptions)
    if kpi:
        return _answer_kpi(dataset, arguments, kpi, assumptions)
    raise NotUnderstood(
        "The offline Copilot did not recognise this question, so it will not guess. "
        "Name a measure such as revenue, orders or margin, or try one of the examples."
    )


def format_kpi(value: float | None, kpi: str, currency: str | None) -> str:
    """Return a KPI value as text."""
    if value is None:
        return "not available"
    if kpi in MONEY_KPIS:
        return format_money(value, currency)
    if kpi == "gross_margin":
        return f"{value:.1%}"
    return f"{value:,.0f}"


# --------------------------------------------------------------------------
# Reading the question
# --------------------------------------------------------------------------


def find_period(
    text: str, span: tuple[date, date] | None
) -> tuple[tuple[str | None, str | None], str]:
    """Return ISO dates and a sentence that explains them."""
    if span is None:
        if re.search(_PERIOD_WORDS, text):
            raise NotUnderstood("The question names a period, but there is no date column.")
        return (None, None), ""
    last = span[1]
    note = f" Counted back from the newest date in the data ({last}), not from today."
    chosen: tuple[date, date] | None = None
    month_start = last.replace(day=1)
    if re.search(r"\ball (time|data|years|periods)\b|since the (start|beginning)|\bso far\b", text):
        # Named dates also replace a period chosen in the toolbar.
        return tuple(map(str, span)), f"All data is used ({span[0]} to {last})."
    if match := re.search(r"\bq([1-4])\s*(?:of\s*)?(\d{4})", text):
        quarter, year = int(match[1]), int(match[2])
        chosen, note = (date(year, 3 * quarter - 2, 1), _month_end(year, 3 * quarter)), ""
    elif match := re.search(rf"\b({'|'.join(_MONTHS)})\s+(\d{{4}})", text):
        month, year = _MONTHS[match[1]], int(match[2])
        chosen, note = (date(year, month, 1), _month_end(year, month)), ""
    elif re.search(r"this month|current month", text):
        chosen = (month_start, _month_end(last.year, last.month))
    elif re.search(r"(last|previous|past) month", text):
        chosen = kpis.get_previous_period(month_start, _month_end(last.year, last.month))
    elif re.search(r"this year|current year", text):
        chosen = (date(last.year, 1, 1), date(last.year, 12, 31))
    elif re.search(r"(last|previous|past) year", text):
        chosen = (date(last.year - 1, 1, 1), date(last.year - 1, 12, 31))
    elif re.search(r"(this|current|last|previous|past) quarter", text):
        first = date(last.year, 3 * ((last.month - 1) // 3) + 1, 1)
        chosen = (first, _month_end(first.year, first.month + 2))
        if not re.search(r"(this|current) quarter", text):
            chosen = kpis.get_previous_period(*chosen)
    elif match := re.search(r"(?:last|past) (\d+) days", text):
        chosen = (date.fromordinal(last.toordinal() - int(match[1]) + 1), last)
    elif match := re.search(r"\b(?:in|for|during|of)\s+((?:19|20)\d{2})\b", text):
        chosen, note = (date(int(match[1]), 1, 1), date(int(match[1]), 12, 31)), ""
    if chosen is None and re.search(_PERIOD_WORDS, text):
        # Using all data instead would answer another question.
        raise NotUnderstood(
            "The offline Copilot did not understand the period. It knows, for example, "
            "'this month', 'last quarter', 'last 30 days', 'in 2025', 'March 2025' and 'Q2 2025'."
        )
    if chosen is None:
        return (None, None), f"No period was named, so all data is used ({span[0]} to {last})."
    return (
        (chosen[0].isoformat(), chosen[1].isoformat()),
        f"Period: {chosen[0]} to {chosen[1]}.{note}",
    )


def _month_end(year: int, month: int) -> date:
    return date(year, month, calendar.monthrange(year, month)[1])


def get_label_options(dataset: Dataset) -> dict[str, list[str]]:
    """Return the names of countries, categories and products in the data."""
    columns = {d: getattr(dataset.roles, d) for d in ("country", "category", "product")}
    return {d: kpis.get_filter_options(dataset.df[c]) for d, c in columns.items() if c}


def find_filters(text: str, options: dict[str, list[str]]) -> list[dict]:
    """Find names of countries, categories and products in the question."""
    filters = []
    for dimension, labels in options.items():
        found = [
            label for label in labels
            if len(label) >= 3 and label.lower() not in _QUESTION_WORDS and re.search(rf"(?<!\w){re.escape(label.lower())}(?!\w)", text)
        ]  # fmt: skip
        # "Home Lamp" should not also select a product called "Lamp".
        found = [f for f in found if not any(f != o and f.lower() in o.lower() for o in found)]
        if found:
            filters.append({"dimension": dimension, "values": found})
    return filters


def find_dimension(text: str, filters: list[dict]) -> str | None:
    filtered = {f["dimension"] for f in filters}
    for dimension, words in _DIMENSION_WORDS:
        if dimension not in filtered and re.search(rf"\b(?:{words})", text):
            return dimension
    return None


def find_limit(text: str, default: int) -> int:
    match = re.search(rf"\b(?:top|best|worst|bottom|the)\s+(\d+|{'|'.join(_NUMBER_WORDS)})\b", text)
    if not match:
        return default
    value = _NUMBER_WORDS.get(match[1]) or int(match[1])
    return min(max(value, 1), 25)


# --------------------------------------------------------------------------
# Writing the answer
# --------------------------------------------------------------------------


def _answer_kpi(dataset, arguments, kpi, assumptions):
    reason = kpis.get_missing_requirement(dataset.roles, kpi)
    if reason:
        raise ToolError(f"{KPI_NAMES[kpi]} cannot be calculated. {reason}")
    result = run_tool(dataset, "get_kpis", arguments)
    if kpi not in result.values:
        raise ToolError(f"{KPI_NAMES[kpi]} has no value for this selection.")
    value = format_kpi(result.values[kpi], kpi, dataset.currency)
    return f"**{KPI_NAMES[kpi]}** is **{value}**.", [result], assumptions


def _answer_ranking(dataset, text, arguments, kpi, dimension, assumptions):
    is_lowest = re.search(LOWEST_WORDS, text)
    # The calculation leaves out a filter on the ranked column and says so in a note.
    column = getattr(dataset.roles, dimension)
    assumptions = [a for a in assumptions if not a.startswith(f"Filter of the toolbar: {column}:")]
    result = run_tool(
        dataset, "rank_items",
        arguments | {"dimension": dimension, "kpi": kpi, "limit": find_limit(text, 5),
                     "order": "lowest" if is_lowest else "highest"},
    )  # fmt: skip
    lines = []
    for row in result.table.to_dict("records"):
        line = f"1. **{row[dimension]}**: {format_kpi(row['value'], kpi, dataset.currency)}"
        if not pd.isna(row.get("share", float("nan"))):
            line += f" ({row['share']:.1%})"
        lines.append(line)
    word = "Lowest" if is_lowest else "Highest"
    return f"{word} {KPI_NAMES[kpi].lower()} by {dimension}:\n\n" + "\n".join(lines), [result], assumptions


def _answer_trend(dataset, text, arguments, kpi, assumptions):
    step = "month"
    for word, name in (("dai|per day", "day"), ("quarter", "quarter"), ("year", "year")):
        if re.search(word, text) and not re.search(r"month", text):
            step = name
            break
    result = run_tool(dataset, "get_trend", arguments | {"kpi": kpi, "step": step})
    answer = f"The chart shows **{KPI_NAMES[kpi].lower()} per {step}**."
    if result.values:
        v = result.values
        answer += (
            f" The highest complete {step} started on {v['highest_period']} with "
            f"{format_kpi(v['highest'], kpi, dataset.currency)}; the lowest on "
            f"{v['lowest_period']} with {format_kpi(v['lowest'], kpi, dataset.currency)}."
        )
    return answer, [result], assumptions


def _answer_comparison(dataset, text, arguments, kpi, assumptions):
    span = dataset.span
    if span is None:
        raise ToolError("A comparison needs a date column.")
    if arguments["start"] is None and dataset.period:
        arguments = arguments | {"start": str(dataset.period[0]), "end": str(dataset.period[1])}
    elif arguments["start"] is None:
        chosen = kpis.get_preset_range("last_month", *span)
        if chosen is None:
            raise ToolError("The data does not contain a complete month to compare.")
        arguments = arguments | {"start": str(chosen[0]), "end": str(chosen[1])}
        assumptions = [a for a in assumptions if not a.startswith("No period")]
        assumptions.append(f"No period was named, so the last full month is used ({chosen[0]:%B %Y}).")
    mode = "last_year" if re.search(r"(with|to|than) (the )?(same|last year)|year[- ]over", text) else dataset.comparison
    result = run_tool(dataset, "compare_periods", arguments | {"kpi": kpi, "compare_with": mode})
    v, money = result.values, dataset.currency
    change = v["change"]
    direction = "rose" if change > 0 else "fell" if change < 0 else "did not change"
    answer = f"**{KPI_NAMES[kpi]} {direction}**"
    if change:
        if kpi == "gross_margin":
            answer += f" by {abs(change) * 100:.1f} percentage points"
        else:
            answer += f" by {format_kpi(abs(change), kpi, money)}"
            if v["change_percent"] is not None:
                answer += f" ({abs(v['change_percent']):.1f}%)"
    answer += (
        f", from {format_kpi(v['earlier'], kpi, money)} to {format_kpi(v['current'], kpi, money)}."
    )
    asked_down = re.search(r"decreas|drop|declin|fall|fell|down|lower", text)
    asked_up = re.search(r"increas|grow|rise|rose|higher", text)
    if (asked_down and change > 0) or (asked_up and change < 0):
        answer = f"The data shows the opposite of what the question assumes. {answer}"
    if "change_from_number_of_orders" in v:
        answer += (
            "\n\n**What the change consists of:** the number of orders accounts for "
            f"{format_money(v['change_from_number_of_orders'], money)} and the average order "
            f"value for {format_money(v['change_from_average_order_value'], money)}."
        )
    if result.table is not None and change:
        moved = result.table[result.table["change"] * change > 0].head(3)
        if len(moved):
            names = "; ".join(
                f"{row['item']} ({format_kpi(row['change'], kpi, money)})"
                for row in moved.to_dict("records")
            )
            answer += f" The largest movements in this direction: {names}."
    answer += (
        "\n\nThe data shows *where* the change happened, not the reason behind it, such as "
        "a promotion or missing stock."
    )
    return answer, [result], assumptions


def _find_forecast_kpi(text: str) -> tuple[str, list[str]]:
    kpi = next((k for k, words in KPI_WORDS if re.search(words, text)), None)
    if kpi is None:
        return "revenue", ["No measure was named, so this is about net revenue."]
    if kpi not in FORECAST_KPIS:
        raise ToolError(f"{KPI_NAMES[kpi]} is not available for this kind of question.")
    return kpi, []


def _answer_forecast(dataset, text):
    kpi, assumptions = _find_forecast_kpi(text)
    match = re.search(r"next (\d+)", text)
    ahead = int(match[1]) if match else 1
    step = "day" if "day" in text else "week" if "week" in text else "month"
    if not match and "month" not in text and "week" not in text:
        ahead = 3 if step == "month" else 7
        assumptions.append(f"No period was named, so the next {ahead} {step}s are estimated.")
    result = run_tool(dataset, "get_forecast", {"kpi": kpi, "step": step, "periods_ahead": ahead})
    show = lambda value: format_kpi(value, kpi, dataset.currency)  # noqa: E731
    lines = [
        f"- **{row['period']:%d %b %Y}**: {show(row['forecast'])} "
        f"(likely between {show(row['low'])} and {show(row['high'])})"
        for row in result.table.head(12).to_dict("records")
    ]
    text = f"**Estimate** of {KPI_NAMES[kpi].lower()} per {step}:\n\n" + "\n".join(lines)
    error = result.values["average_error_in_test"]
    text += f"\n\nIn a test on past data, this method was off by {show(error)} per {step} on average."
    return text, [result], assumptions


def _answer_unusual(dataset, text):
    kpi, assumptions = _find_forecast_kpi(text)
    step = "week" if "week" in text else "month" if "month" in text else "day"
    result = run_tool(dataset, "get_unusual_periods", {"kpi": kpi, "step": step})
    if result.table is None:
        return f"No {step} stands out from the {step}s around it.", [result], assumptions
    lines = [
        f"1. **{row['period']:%d %b %Y}** ({row['kind'].lower()}): "
        f"{format_kpi(row['value'], kpi, dataset.currency)}, {row['reason']}"
        for row in result.table.head(5).to_dict("records")
    ]
    intro = f"{result.values['found']} of {result.values['checked']} {step}s stand out"
    intro += " (the five most unusual):" if result.values["found"] > 5 else ":"
    return f"{intro}\n\n" + "\n".join(lines), [result], assumptions


def _answer_segments(dataset):
    result = run_tool(dataset, "get_customer_segments", {"start": None, "end": None, "filters": None})
    lines = [
        f"- **{row['segment']}**: {row['customers']:,} customers, "
        f"{row['revenue_share']:.1%} of revenue. {row['meaning']}."
        for row in result.table.to_dict("records")
    ]
    return "Customers by recency, frequency and spending:\n\n" + "\n".join(lines), [result], []


def _answer_findings(dataset, text):
    result = run_tool(dataset, "get_findings", {})
    table = result.table
    only_risks = re.search(r"risk|threat|worr|problem", text)
    if only_risks:
        table = table[table["kind"] == "risk"]
        intro = "Risks found by fixed rules:"
    else:
        table = table[table["suggestion"] != ""]
        intro = "Points to consider, based on fixed rules:"
    limit = find_limit(text, 5)
    if table.empty:
        what = "risk" if only_risks else "suggestion"
        return f"No {what} passes the thresholds of the fixed rules.", [result], []
    lines = []
    for row in table.head(limit).to_dict("records"):
        line = f"1. **{row['title']}** (fact): {row['finding']}"
        if row["suggestion"]:
            line += f" *Suggestion:* {row['suggestion']}"
        lines.append(line)
    if only_risks and len(table) < limit:
        intro = f"The rules found {len(table)} risk{'s' if len(table) > 1 else ''}, not {limit}:"
        if not re.search(r"\b(top|the)\s+(\d+|\w+)\b.*risk", text):
            intro = "Risks found by fixed rules:"
    notes = ["The rules only look at the figures. They do not know the market or your plans."]
    return f"{intro}\n\n" + "\n".join(lines), [result], notes
