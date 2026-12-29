"""The Explore page: any metric by any column, and statistics of single columns."""

from collections.abc import Callable
from dataclasses import replace

import pandas as pd
import plotly.express as px
import streamlit as st

from dashboard import kpi_view
from dashboard.cards import get_comparison_name, make_card, make_custom_card, show_cards
from dashboard.chart_style import (
    CHART_COLOR, PERCENT_FORMAT, get_label_formats, style_chart,
)  # fmt: skip
from dashboard.charts import filter_by_label, get_chart_key, is_filterable, zoom_into_point
from dashboard.data_view import percent_config
from dashboard.datasets import OpenData, detect_column_types
from dashboard.kpi_view import Display, Period, escape
from dashboard.page_parts import open_header, show_ask_ai, show_export
from dashboard.selection import Selection, Source, choose_selection
from src import analytics, column_roles, kpis
from src.column_roles import ColumnRoles
from src.kpis import KpiKey

MAX_CATEGORIES_SHOWN = 10
AGGREGATION_CHOICES = {
    "Sum": "sum",
    "Average": "mean",
    "Median": "median",
    "Count of values": "count",
}
KPI_LABELS: dict[KpiKey, str] = {
    "revenue": "Revenue",
    "orders": "Orders",
    "average_order_value": "Average order value",
    "customers": "Customers",
    "units_sold": "Units sold",
}
AGGREGATION_LABELS = {
    "mean": "Average",
    "sum": "Sum",
    "median": "Median",
    "count": "Count of values",
}


QUESTIONS = [
    "What are the monthly orders?",
    "Which products sold the most units?",
    "How did average order value change?",
]


# A fragment re-runs alone, so using a filter does not run the rest of the app.
@st.fragment
def show_explore(data: OpenData) -> None:
    buttons = open_header("Explore")
    with buttons:
        show_ask_ai(QUESTIONS)
    metrics, statistics = st.tabs(
        ["KPIs and metrics", "Distribution and statistics"], key="explore_tab",
        on_change="rerun",
    )  # fmt: skip
    # Only calculated while the tab is open, because each reads the whole dataset.
    if metrics.open:
        with metrics:
            show_dashboard(data.source, buttons)
    if statistics.open:
        with statistics:
            st.caption("This tab always describes the complete dataset, without filters.")
            show_numeric_text_warning(data.original)
            show_analytics(data.source.data, data.source.percentages)


# --------------------------------------------------------------------------
# KPIs and metrics
# --------------------------------------------------------------------------


def show_dashboard(source: Source, buttons) -> None:
    """Show every KPI and any numeric column, by any step and any group."""
    selection = choose_selection(source)
    if selection is None:
        return
    with buttons:
        show_export("Explore", selection, ())
    df, roles, currency = source.data, selection.roles, selection.currency
    metric, aggregation = choose_metric(df, roles, source.percentages)
    displays = get_displays(currency, metric, aggregation, source.percentages)
    selected, earlier = selection.selected, selection.earlier
    if metric:
        column = kpis.prepare_data(df, ColumnRoles(), None, metric)["metric"]
        selected = selected.assign(metric=column.loc[selected.index])
        if earlier is not None:
            earlier = earlier.assign(metric=column.loc[earlier.index])
        selection = replace(selection, selected=selected, earlier=earlier)

    results = kpis.calculate_kpis(selected, roles, currency)
    available = [key for key, kpi in results.items() if kpi.value is not None]
    cards = [make_card(selection, key, displays[key]) for key in available]
    missing = [(displays[k].label, kpi.reason) for k, kpi in results.items() if kpi.value is None]
    if metric:
        card = make_custom_card(
            selection, displays["metric"],
            lambda rows: kpis.calculate_value(rows, "metric", aggregation),
            f"{AGGREGATION_LABELS[aggregation]} of the column", "neutral", source=metric,
        )  # fmt: skip
        if card.value is None:
            missing.append((displays["metric"].label, "The selected rows have no values."))
        else:
            available.append("metric")
            cards.append(card)
    if cards:
        show_cards(selection, cards, "explore")
    if missing:
        lines = [f"- {escape(label)}: {escape(reason)}" for label, reason in missing]
        st.caption("**Not available**\n" + "\n".join(lines))
    show_notes(selection.data, selected, currency, selection.period, selection.filters,
               source.cleaning_report)  # fmt: skip
    if available:
        with st.container(key="card_explore_charts"):
            show_charts(selection, available, displays, aggregation)


def choose_metric(
    df: pd.DataFrame, roles: ColumnRoles, percentages: list[str]
) -> tuple[str | None, str]:
    """Let the user add a KPI for any numeric column."""
    columns = analytics.get_numeric_columns(df)
    if not columns:
        return None, "sum"
    default = None
    if all(kpis.get_missing_requirement(roles, key) for key in KPI_LABELS):
        # Without any sales columns, start with a number that is not an ID.
        ids = column_roles.get_id_columns(df)
        default = next((i for i, name in enumerate(columns) if name not in ids), None)
    left, right = st.columns(2)
    metric = left.selectbox(
        "Other metric",
        columns,
        index=default,
        placeholder="Add any numeric column",
        key=kpi_view.make_key("metric"),
        persist_state="session",
    )
    aggregation = "mean"
    if metric:
        aggregation = right.selectbox(
            "Metric calculation",
            list(AGGREGATION_LABELS),
            format_func=AGGREGATION_LABELS.get,
            key=kpi_view.make_key("aggregation"),
            persist_state="session",
        )
    if metric in percentages and aggregation == "sum":
        st.caption("Adding up percentages rarely has a business meaning.")
    return metric, aggregation


def get_displays(
    currency: str | None, metric: str | None, aggregation: str, percentages: list[str]
) -> dict[KpiKey, Display]:
    displays = {key: Display(label) for key, label in KPI_LABELS.items()}
    for key in ("revenue", "average_order_value"):
        displays[key] = Display(KPI_LABELS[key], currency, decimals=2)
    if metric:
        is_count = aggregation == "count"
        displays["metric"] = Display(
            f"{AGGREGATION_LABELS[aggregation]} of {metric}",
            currency=None if is_count else column_roles.get_currency(metric),
            decimals=0 if is_count else 2,
            is_percentage=metric in percentages and not is_count,
        )
    return displays


def show_notes(
    data: pd.DataFrame,
    selected: pd.DataFrame,
    currency: str | None,
    period: Period | None,
    filters: kpis.Filters,
    cleaning_report: list[str],
) -> None:
    """Explain everything that affects the numbers above."""
    notes = []
    has_values = any(filters.values.values())
    if "amount" in data:
        notes += describe_amounts(kpis.count_amounts(selected), currency)
        if "order" in data:
            returned = kpis.count_returned_orders(selected)
            if returned:
                notes.append(
                    f"Orders do not include {kpi_view.count(returned, 'return')} (orders with a "
                    "negative total). This is judged on the complete order, before any "
                    "filter. Returns still reduce revenue."
                )
            if has_values:
                notes.append(
                    "Average order value covers only the order lines that match the "
                    "filters, not the full orders."
                )
    if period:
        undated = int(data["date"].isna().sum())
        if undated:
            effect = "left out of this period" if filters.start else "included above"
            notes.append(
                f"{kpi_view.count(undated, 'row')} without a date: {effect}, "
                "and never part of the trend."
            )
        if period.chosen and (
            period.chosen[1] > period.last or period.chosen[0] < period.first
        ):
            notes.append(
                "The chosen period is not fully covered: the data runs from "
                f"{kpi_view.format_range(period.first, period.last)}."
            )
    if any(change.startswith("Filled") for change in cleaning_report):
        notes.append(
            "Cleaning filled missing values, and the filled values are part of these "
            "figures. 'Unknown' is not counted as an order or customer. If an ID "
            "column holds numbers, convert it to text before filling."
        )
    if any("duplicate row" in change for change in cleaning_report):
        notes.append(
            "Cleaning removed duplicate rows. Genuine repeated order lines may be "
            "missing from these figures."
        )
    if notes:
        st.caption("**About these figures**\n" + "\n".join(f"- {n}" for n in notes))


def describe_amounts(coverage: kpis.AmountCoverage, currency: str | None) -> list[str]:
    """Explain which rows are part of revenue."""
    notes = []
    if coverage.with_amount < coverage.rows:
        unit = f"{currency} amounts" if currency else "amounts"
        gaps = []
        if coverage.only_other_currency:
            gaps.append(
                f"{coverage.only_other_currency:,} only in another currency"
            )
        if coverage.without_amount:
            gaps.append(f"{coverage.without_amount:,} without any amount")
        notes.append(
            f"Revenue and average order value use the {coverage.with_amount:,} of "
            f"{kpi_view.count(coverage.rows, 'row')} that have {unit} ({', '.join(gaps)}). "
            "Orders, customers and units sold still include all selected rows."
        )
    if currency is None and coverage.with_amount:
        notes.append("The currency is not known, so amounts are shown without one.")
    return notes


def show_charts(
    selection: Selection,
    available: list[KpiKey],
    displays: dict[KpiKey, Display],
    aggregation: str,
) -> None:
    df, selected = selection.source.data, selection.selected
    st.subheader("Charts")
    left, middle, right = st.columns(3)
    kpi = left.selectbox(
        "Show",
        available,
        format_func=lambda key: displays[key].label,
        key=kpi_view.make_key("chart-kpi"),
        persist_state="session",
    )
    if selection.dates:
        start, end = selection.dates
        days = (end - start).days
        grain = middle.selectbox(
            "Trend",
            list(kpi_view.GRAIN_LABELS),
            index=0 if days <= 62 else 1 if days <= 5 * 366 else 3,
            format_func=kpi_view.GRAIN_LABELS.get,
            # A new period starts with the most readable step again.
            key=kpi_view.make_key(f"grain-{start}-{end}"),
            persist_state="session",
        )
        kpi_view.show_trend(selected, kpi, grain, start, end, displays[kpi], aggregation,
                            *make_zoom(selection, grain))  # fmt: skip

    groups = get_group_columns(df, selection.roles)
    if groups:
        group = right.selectbox(
            "Compare by", groups, key=kpi_view.make_key("group"), persist_state="session"
        )
        kpi_view.show_breakdown(selected, kpi, df[group], displays[kpi], aggregation,
                                *make_filter(selection, group))  # fmt: skip


def make_zoom(selection: Selection, grain: kpis.Grain) -> tuple[str, Callable[[], None]]:
    """Return the key and the click action of the trend: open the clicked period."""
    key = get_chart_key("explore-trend")
    is_last_year = get_comparison_name(selection) == "vs last year"
    return key, lambda: zoom_into_point(key, grain, selection.dates, is_last_year)


def make_filter(selection: Selection, group: str) -> tuple[str, Callable[[], None] | None]:
    """Return the key and the click action of the bars: filter by the clicked value."""
    key = get_chart_key("explore-bars")
    if not is_filterable(selection, group):
        return key, None
    return key, lambda: filter_by_label(key, group)


def get_group_columns(df: pd.DataFrame, roles: ColumnRoles) -> list[str]:
    """Return the columns to compare by, starting with the detected ones."""
    main = [c for c in (roles.category, roles.country, roles.product) if c]
    others = [
        column
        for column in analytics.get_category_columns(df)
        if not pd.api.types.is_datetime64_any_dtype(df[column])
    ]
    return list(dict.fromkeys(main + others))


# --------------------------------------------------------------------------
# Distribution and statistics
# --------------------------------------------------------------------------



def quote_name(name: str) -> str:
    """Backticks stop Markdown in a column name from being interpreted."""
    return f"`{name.replace('`', chr(39))}`"


def show_numeric_text_warning(original: pd.DataFrame) -> None:
    """Name the columns that look numeric but are left out because they are text."""
    converted = st.session_state.get("conversions", {})
    columns = [
        detection.column
        for detection in detect_column_types(original)
        # Any conversion counts as a decision, including "keep it as text".
        if detection.is_numeric_text and detection.column not in converted
    ]
    if columns:
        names = ", ".join(quote_name(name) for name in columns)
        st.warning(
            f"These columns look numeric but are stored as text: {names}. "
            "They are not included in the numerical analytics below. To include "
            "them, convert them under **Cleaning**. If a column is really "
            "a code, convert it to Text there to hide this message."
        )


def show_analytics(df: pd.DataFrame, percentages: list[str]) -> None:
    df = df.drop(columns=choose_left_out_ids(df))
    numeric_columns = analytics.get_numeric_columns(df)
    if not numeric_columns:
        st.info("This dataset has no numeric columns to analyse.")
        return

    with st.container(key="card_statistics"):
        st.subheader("Descriptive statistics")
        show_numeric_summary(analytics.get_numeric_summary(df), percentages)
    with st.container(key="card_histogram"):
        st.subheader("Distribution")
        show_histogram(df, numeric_columns, percentages)
    with st.container(key="card_categories"):
        st.subheader("Compare categories")
        category_columns = analytics.get_category_columns(df)
        if category_columns:
            show_category_chart(df, category_columns, numeric_columns, percentages)
        else:
            st.info("No column with 50 or fewer distinct values is available to group by.")


def show_histogram(df: pd.DataFrame, numeric_columns: list[str], percentages: list[str]) -> None:
    column = st.selectbox("Numeric column", numeric_columns)
    values = choose_histogram_values(df[column], column in percentages)
    histogram = px.histogram(
        values, x=column, nbins=30, color_discrete_sequence=[CHART_COLOR]
    )
    histogram.update_layout(yaxis_title="Rows", bargap=0.05)
    if column in percentages:
        histogram.update_xaxes(tickformat=PERCENT_FORMAT, hoverformat=PERCENT_FORMAT)
    st.plotly_chart(style_chart(histogram, 340), width="stretch", alt=f"Distribution of {column}")


def choose_left_out_ids(df: pd.DataFrame) -> list[str]:
    """Return the numeric ID columns to leave out; the user can include any of them."""
    ids = column_roles.get_id_columns(df)
    if not ids:
        return []
    included = st.multiselect(
        "Include columns that look like identifiers",
        ids,
        placeholder="None included",
        help="Their names suggest IDs, and adding up IDs has no meaning. Include a "
        "column if it holds real numbers, such as sales in a column called Mobile.",
        # The dataset is part of the key, so a new file starts with none included.
        key=f"{st.session_state['dataset_id']}-included-ids",
    )
    left_out = [name for name in ids if name not in included]
    if left_out:
        names = ", ".join(quote_name(name) for name in left_out)
        st.caption(f"Left out because they look like identifiers: {names}.")
    return left_out


def choose_histogram_values(series: pd.Series, is_percentage: bool) -> pd.DataFrame:
    """Leave out extreme values that would squeeze all others into one bar."""
    limits = analytics.get_typical_range(series)
    if limits is None or st.toggle("Include extreme values"):
        return series.to_frame()
    typical = series[series.between(*limits)]
    low, high = (f"{v:.1%}" if is_percentage else f"{v:,.10g}" for v in limits)
    st.caption(
        f"Showing values from {low} to {high}. {series.count() - len(typical):,} of "
        f"{series.count():,} values are outside this range; the statistics above "
        "include them."
    )
    return typical.to_frame()


def show_numeric_summary(summary: pd.DataFrame, percentages: list[str]) -> None:
    """Show the statistics, with percentage columns in their own table."""
    is_percentage = summary["Column"].isin(percentages)
    if not is_percentage.all():
        st.dataframe(summary[~is_percentage], width="stretch", hide_index=True)
    if is_percentage.any():
        st.write("**Percentage columns**")
        statistics = [c for c in summary.columns if c not in ("Column", "Count")]
        st.dataframe(
            summary[is_percentage],
            width="stretch",
            hide_index=True,
            column_config=percent_config(statistics),
        )


def show_category_chart(
    df: pd.DataFrame,
    category_columns: list[str],
    numeric_columns: list[str],
    percentages: list[str],
) -> None:
    left, middle, right = st.columns(3)
    category = left.selectbox("Group by", category_columns)
    metric = middle.selectbox("Metric", numeric_columns)
    label = right.selectbox("Calculation", list(AGGREGATION_CHOICES))

    result = analytics.aggregate_by_category(
        df, category, metric, AGGREGATION_CHOICES[label]
    )
    top = result.head(MAX_CATEGORIES_SHOWN)
    if len(result) > len(top):
        st.caption(f"Showing the top {len(top)} of {len(result)} categories.")

    value_title = f"{label} of {metric}"
    chart = px.bar(
        top,
        x="value",
        y="category",
        orientation="h",
        labels={"value": value_title, "category": category},
        color_discrete_sequence=[CHART_COLOR],
    )
    # Counting the values of a percentage column gives a normal number.
    is_percentage = metric in percentages and AGGREGATION_CHOICES[label] != "count"
    chart.update_traces(texttemplate=get_label_formats(top["value"], is_percentage))
    if is_percentage:
        chart.update_xaxes(tickformat=PERCENT_FORMAT, hoverformat=PERCENT_FORMAT)
    # "category" keeps labels such as "2024" from being treated as numbers;
    # "reversed" puts the largest bar at the top.
    chart.update_yaxes(type="category", autorange="reversed")
    st.plotly_chart(style_chart(chart), width="stretch", alt=f"{value_title} by {category}")
