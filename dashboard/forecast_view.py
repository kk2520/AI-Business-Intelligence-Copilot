"""The Forecasting page: estimates, unusual values and statistics."""

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from dashboard import kpi_view
from dashboard.chart_style import CHART_COLOR, SECOND_COLOR, style_chart
from dashboard.kpi_view import escape
from dashboard.page_parts import make_file_name, open_page
from dashboard.selection import (
    Selection, Source, money, number, show_metrics, show_table,
)  # fmt: skip
from src import anomalies, business, forecasting, kpis, stats
from src.ai_tools import FORECAST_KPIS, KPI_NAMES, MONEY_KPIS
from src.forecasting import Forecast, ForecastError

STEPS = {"day": "Daily", "week": "Weekly", "month": "Monthly", "quarter": "Quarterly"}
DEFAULT_HORIZON = {"day": 14, "week": 4, "month": 3, "quarter": 1}
BAND_COLOR = "rgba(235, 104, 52, 0.22)"  # SECOND_COLOR, mostly transparent


QUESTIONS = [
    "What is the revenue forecast for the next 3 months?",
    "How many orders can we expect next month?",
    "Which days had unusual revenue?",
]


@st.fragment
def show_forecasting(source: Source) -> None:
    selection = open_page("Forecasting", source, QUESTIONS, mode="history", needs_revenue=False)
    if selection is None:
        return
    forecast, unusual, statistics = st.tabs(
        ["Forecast", "Unusual values", "Statistics"], key="forecast_tab", on_change="rerun"
    )
    if forecast.open:
        with forecast:
            show_forecast(selection)
    if unusual.open:
        with unusual:
            show_unusual(selection)
    if statistics.open:
        with statistics:
            show_statistics(selection)


def choose_series(selection: Selection, key: str) -> tuple[str, str] | None:
    """Let the user choose a KPI and a step, or explain why there is nothing to choose."""
    if not selection.dates:
        st.info("This needs a date column. Convert or choose one first.")
        return None
    data, roles = selection.data, selection.roles
    available = [
        k for k in FORECAST_KPIS
        if not kpis.get_missing_requirement(roles, k) and business.calculate(data, roles, k) is not None
    ]  # fmt: skip
    if not available:
        st.info("This needs revenue, orders, units or customers. Choose the columns above.")
        return None
    left, right = st.columns(2)
    kpi = left.selectbox("Measure", available, format_func=KPI_NAMES.get, key=f"{key}_kpi",
                         persist_state="session")  # fmt: skip
    days = (selection.dates[1] - selection.dates[0]).days
    default = "month" if days > 420 else "week" if days > 100 else "day"
    step = right.selectbox("Step", list(STEPS), list(STEPS).index(default), format_func=STEPS.get,
                           key=f"{key}_step", persist_state="session")  # fmt: skip
    return kpi, step


def get_display(kpi: str, selection: Selection) -> kpi_view.Display:
    name = KPI_NAMES[kpi]
    return money(selection.currency, name) if kpi in MONEY_KPIS else number(name)


# --------------------------------------------------------------------------
# Forecast
# --------------------------------------------------------------------------


def show_forecast(selection: Selection) -> None:
    chosen = choose_series(selection, "forecast")
    if chosen is None:
        return
    kpi, step = chosen
    ahead = st.slider(
        f"{STEPS[step]} periods ahead", 1, forecasting.MAX_HORIZON[step], DEFAULT_HORIZON[step],
        key=f"forecast_ahead_{step}",
    )  # fmt: skip
    st.caption("The history runs up to the end of the chosen period. Custom dates also set its start.")
    history, notes = forecasting.get_history(selection.selected, kpi, step, *selection.dates)
    try:
        forecast = forecasting.make_forecast(history, step, ahead)
    except ForecastError as error:
        st.info(str(error))
        return
    display = get_display(kpi, selection)
    show_forecast_cards(forecast, display, ahead, step)
    with st.container(key="card_forecast_chart"):
        st.subheader(f"{escape(display.label)}: actual and estimate")
        show_forecast_chart(forecast, display)
        st.info(
            "**This is an estimate, not a promise.** It only continues patterns of the past. "
            "It does not know about promotions, prices, stock or competitors."
        )
        for note in (*notes, *forecast.notes):
            st.caption(f"- {escape(note)}")
    with st.container(key="wrap_forecast"):
        left, right = st.columns(2)
        with left.container(key="card_forecast_table", height="stretch"):
            st.subheader("Estimates")
            show_table(
                forecast.future.round({"forecast": 2, "low": 2, "high": 2}),
                {"period": "Start of period", "forecast": "Estimate", "low": "Low", "high": "High"},
                make_file_name(f"forecast_{kpi}", selection, ".csv"),
            )
        with right.container(key="card_accuracy", height="stretch"):
            st.subheader("How reliable is it?")
            show_accuracy(forecast, display, ahead, step)
    with st.container(key="card_pattern"):
        st.subheader("Trend and repeating pattern")
        show_pattern(history, step)


def show_forecast_cards(forecast: Forecast, display, ahead: int, step: str) -> None:
    future, test = forecast.future, forecast.final_test
    before = forecast.history["value"].tail(ahead).sum()
    metrics = [
        (kpi_view.Display(f"Estimate, next {ahead} {step}s", display.currency, decimals=0),
         future["forecast"].sum(), None, "Sum of the estimates below."),
        (kpi_view.Display(f"Actual, last {ahead} {step}s", display.currency, decimals=0),
         before, None, "The same number of complete periods, just before the forecast."),
        (kpi_view.Display("Average error in the test", display.currency, decimals=0),
         test.mae, None, f"Per {step}, for the newest {test.tests} {step}s, which were hidden "
         "from the method."),
    ]  # fmt: skip
    if test.mape is not None:
        metrics.append((kpi_view.Display("Average error in percent", is_percentage=True),
                        test.mape / 100, None, "The same errors, relative to the actual values."))  # fmt: skip
    show_metrics(metrics)


def show_forecast_chart(
    forecast: Forecast, display, key: str = "forecast_chart", height: int = 380
) -> None:
    history, future = forecast.history, forecast.future
    value_format = kpi_view.value_format(display)
    # The estimate starts at the last actual value, so that the lines connect.
    last = history.tail(1).rename(columns={"value": "forecast"})
    joined = pd.concat([last.assign(low=last["forecast"], high=last["forecast"]), future])
    chart = go.Figure()
    chart.add_scatter(x=joined["period"], y=joined["high"], mode="lines", line_width=0,
                      showlegend=False, hoverinfo="skip")  # fmt: skip
    chart.add_scatter(x=joined["period"], y=joined["low"], mode="lines", line_width=0, fill="tonexty",
                      fillcolor=BAND_COLOR, name="Likely range (about 80%)", hoverinfo="skip")  # fmt: skip
    chart.add_scatter(x=history["period"], y=history["value"], mode="lines", name="Actual",
                      line={"color": CHART_COLOR, "width": 2},
                      hovertemplate=f"%{{x|%d %b %Y}}<br>Actual %{{y:{value_format}}}<extra></extra>")  # fmt: skip
    chart.add_scatter(x=joined["period"], y=joined["forecast"], mode="lines", name="Estimate",
                      line={"color": SECOND_COLOR, "width": 2, "dash": "dash"},
                      hovertemplate=f"%{{x|%d %b %Y}}<br>Estimate %{{y:{value_format}}}<extra></extra>")  # fmt: skip
    chart.update_yaxes(title=kpi_view.axis_title(display), tickformat=kpi_view.axis_format(display),
                       rangemode="tozero")  # fmt: skip
    chart.update_layout(legend={"orientation": "h", "y": -0.18, "yanchor": "top"})
    st.plotly_chart(style_chart(chart, height), width="stretch", key=key,
                    alt=f"{display.label}: past values, estimate and likely range")  # fmt: skip


def show_accuracy(forecast: Forecast, display, ahead: int, step: str) -> None:
    test, simple = forecast.final_test, forecast.baseline_test
    show = lambda value: kpi_view.format_value(value, display)  # noqa: E731
    text = f"{forecast.method}. {forecast.reason}"
    if forecast.method != forecast.baseline:
        text += (
            f" In the final test, its average error was {show(test.mae)}, against "
            f"{show(simple.mae)} for the baseline."
        )
    st.write(f"**Method:** {escape(text)}")
    with st.expander("Test details"):
        st.write(
            f"1. The newest {ahead} {step}s were set aside. 2. On the {step}s before them, every "
            "method made forecasts from several earlier moments, using only what was known then. "
            "3. The best one was chosen. 4. It then had to forecast the hidden periods."
        )
        measures = pd.DataFrame(
            {"Final test": ["Average error (MAE)", "Error that weighs large misses more (RMSE)",
                            "Average error in percent (MAPE)"],
             "Chosen method": [show(test.mae), show(test.rmse), format_percent(test.mape)],
             "Baseline": [show(simple.mae), show(simple.rmse), format_percent(simple.mape)]}
        )  # fmt: skip
        st.dataframe(measures, width="stretch", hide_index=True)
        if test.mape is None:
            st.caption("The percentage is left out, because some actual values are near zero.")
        st.write("**Step 2: average error of every method**")
        st.dataframe(
            forecast.comparison.rename(columns={"method": "Method", "mae": "Average error",
                                                "tests": "Test forecasts"}),
            width="stretch", hide_index=True,
            column_config={"Average error": st.column_config.NumberColumn(format="localized")},
        )  # fmt: skip


def format_percent(value: float | None) -> str:
    return "Not meaningful" if value is None else f"{value:.1f}%"


def show_pattern(history: pd.DataFrame, step: str) -> None:
    try:
        parts = forecasting.decompose(history, step)
    except ForecastError as error:
        st.info(str(error))
        return
    describe = lambda s: "strong" if s > 0.6 else "visible" if s > 0.3 else "weak"  # noqa: E731
    what = {"day": "weekday", "week": "yearly", "month": "yearly", "quarter": "yearly"}[step]
    st.write(
        f"The {what} pattern is **{describe(parts.seasonal_strength)}** and the trend is "
        f"**{describe(parts.trend_strength)}** compared with the irregular ups and downs."
    )
    names = {"trend": "Trend", "season": f"Repeating {what} pattern", "rest": "Irregular rest"}
    long = parts.table.drop(columns="value").melt("period", list(names), "part", "value")
    long["part"] = long["part"].map(names)
    chart = px.line(long, x="period", y="value", facet_row="part", height=520,
                    labels={"period": "", "value": ""}, color_discrete_sequence=[CHART_COLOR])  # fmt: skip
    chart.update_yaxes(matches=None)
    chart.for_each_annotation(lambda a: a.update(text=a.text.split("=")[-1]))
    st.plotly_chart(style_chart(chart), width="stretch", key="pattern_chart",
                    alt="Trend, repeating pattern and irregular rest")  # fmt: skip


# --------------------------------------------------------------------------
# Unusual values
# --------------------------------------------------------------------------


def show_unusual(selection: Selection) -> None:
    st.write(
        "Values that differ strongly from what is usual. Each one is a reason to look, not "
        "proof of a mistake."
    )
    chosen = choose_series(selection, "unusual")
    if chosen:
        with st.container(key="card_unusual"):
            show_unusual_periods(selection, *chosen)
    roles = selection.roles
    column = roles.product or roles.category
    if column and selection.dates and "amount" in selection.data:
        with st.container(key="card_changed"):
            show_changed_products(selection, column)
    if choices := get_outlier_choices(selection):
        with st.container(key="card_outliers"):
            show_outliers(selection, choices)


def show_unusual_periods(selection: Selection, kpi: str, step: str) -> None:
    history, notes = forecasting.get_history(selection.selected, kpi, step, *selection.dates)
    found = anomalies.find_unusual_periods(history, step)
    display = get_display(kpi, selection)
    st.subheader(f"{STEPS[step]} spikes and drops")
    if len(history) < 8:
        st.info(f"This needs at least 8 complete {step}s.")
        return
    chart = px.line(history, x="period", y="value", color_discrete_sequence=[CHART_COLOR],
                    labels={"period": "", "value": kpi_view.axis_title(display)})  # fmt: skip
    chart.add_scatter(x=found["period"], y=found["value"], mode="markers", name="Unusual",
                      marker={"color": SECOND_COLOR, "size": 10}, customdata=found[["reason"]],
                      hovertemplate="%{x|%d %b %Y}<br>%{customdata[0]}<extra></extra>")  # fmt: skip
    chart.update_yaxes(tickformat=kpi_view.axis_format(display), rangemode="tozero")
    chart.update_layout(height=320, showlegend=False)
    st.plotly_chart(style_chart(chart), width="stretch", key="unusual_chart",
                    alt=f"{display.label} per {step} with unusual values marked")  # fmt: skip
    for note in notes:
        st.caption(escape(note))
    if found.empty:
        st.success(f"None of the {len(history)} {step}s stands out.")
        return
    st.write(f"{len(found)} of {len(history)} {step}s stand out:")
    show_table(found, {"period": "Start", "kind": "Kind", "value": "Value", "expected": "Usual",
                       "reason": "Why it was flagged"}, "unusual_periods.csv")  # fmt: skip


def show_changed_products(selection: Selection, column: str) -> None:
    st.subheader(f"{column}: sudden changes")
    month = kpis.get_preset_range("last_month", *selection.dates)
    if month is None:
        st.info("This needs at least one complete month.")
        return
    found = anomalies.find_changed_items(
        selection.selected, selection.source.data[column], pd.Timestamp(month[0])
    )
    st.caption(f"{month[0]:%B %Y} compared with the six months before, for items that sell regularly.")
    if found.empty:
        st.success("No item broke with its own past.")
        return
    show_table(found, {"item": column, "usual": "Usual per month", "latest": f"{month[0]:%B %Y}",
                       "change": "Change", "reason": "Why it was flagged"}, "changed_items.csv")  # fmt: skip


def get_outlier_choices(selection: Selection) -> dict[str, tuple[str, str, str]]:
    """Return name -> (column to group by, value, what one group is)."""
    roles, data = selection.roles, selection.selected
    choices = {}
    if roles.order and "amount" in data:
        choices["Order values"] = (roles.order, "amount", "orders")
    if roles.order and roles.quantity:
        choices["Units per order"] = (roles.order, "quantity", "orders")
    if roles.customer and "amount" in data:
        choices["Customer revenue"] = (roles.customer, "amount", "customers")
    if roles.product and "amount" in data:
        choices["Product revenue"] = (roles.product, "amount", "products")
    return choices


def show_outliers(selection: Selection, choices: dict[str, tuple[str, str, str]]) -> None:
    data, df = selection.selected, selection.source.data
    st.subheader("Outliers")
    name = st.selectbox("Look at", list(choices), key="outlier_choice")
    column, value, what = choices[name]
    totals = data[value].groupby(df[column].reindex(data.index).astype("str")).sum()
    found = anomalies.find_outliers(totals[totals.index != "nan"], what)
    if found.empty:
        st.success(f"No outliers among {len(totals):,} {what}.")
        return
    st.caption("Only values above zero are compared. Up to 50 are listed, the largest first.")
    show_table(found, {"name": column, "value": name, "times_usual": "Times the median",
                       "reason": "Why it was flagged"}, "outliers.csv")  # fmt: skip


# --------------------------------------------------------------------------
# Statistics
# --------------------------------------------------------------------------


def show_statistics(selection: Selection) -> None:
    df = selection.source.data.loc[selection.selected.index]
    table = stats.describe_numbers(df)
    if table.empty:
        st.info("There are no numeric columns to describe.")
        return
    with st.container(key="card_numbers"):
        st.subheader("Numeric columns")
        show_numbers(table)
    with st.container(key="card_distribution"):
        show_distribution(df, table["column"].tolist())
    with st.container(key="card_relations"):
        st.subheader("Relationships")
        show_relationships(df)


def show_numbers(table: pd.DataFrame) -> None:
    show_table(table, {
        "column": "Column", "values": "Values", "mean": "Average", "median": "Median",
        "deviation": "Standard deviation", "minimum": "Lowest", "quartile_1": "25% are below",
        "quartile_3": "75% are below", "maximum": "Highest", "outliers": "Far-out values",
        "shape": "Shape",
    }, "statistics.csv")  # fmt: skip
    st.caption("Far-out values lie more than 1.5 times the middle half's width outside it. "
               "With uneven data, many normal values do.")  # fmt: skip


def show_distribution(df: pd.DataFrame, columns: list[str]) -> None:
    column = st.selectbox("Distribution of", columns, key="distribution_column")
    values = df[column].dropna()
    low, high = values.quantile([0.01, 0.99])
    shown = values[values.between(low, high)]
    counts = px.histogram(shown, nbins=40, color_discrete_sequence=[CHART_COLOR],
                          labels={"value": column})  # fmt: skip
    counts.update_layout(showlegend=False, height=300, bargap=0.05,
                         yaxis_title="Rows", xaxis_title=column)  # fmt: skip
    st.plotly_chart(style_chart(counts), width="stretch", key="distribution_chart",
                    alt=f"Distribution of {column}")  # fmt: skip
    st.caption(f"The highest and lowest 1% are not shown ({len(values) - len(shown):,} rows).")



def show_relationships(df: pd.DataFrame) -> None:
    pairs = stats.calculate_correlations(df)
    if pairs.empty:
        st.info("This needs at least two numeric columns with ten rows.")
        return
    show_table(pairs, {"first": "Column", "second": "And", "correlation": "Correlation",
                       "meaning": "Meaning"}, "correlations.csv")  # fmt: skip
    st.caption(
        "Spearman rank correlation, from -1 to 1. Two columns that move together do not prove "
        "that one causes the other."
    )
