"""The AI Copilot page: questions in plain language, answered with checked numbers."""

import os

import plotly.express as px
import streamlit as st

from dashboard import kpi_view
from dashboard.auth_view import write_audit
from dashboard.chart_style import CHART_COLOR, style_chart
from dashboard.selection import (
    Selection, Source, choose_selection, money, number, percent, show_table,
)  # fmt: skip
from src import ai_analyst, ai_claude, ai_offline
from src.ai_analyst import Answer
from src.ai_tools import KPI_NAMES, MONEY_KPIS, Dataset, ToolResult
from src.app_mode import is_public_demo

DEFAULT_BUDGET = 1.0
MAX_REQUESTS = 100  # Per session, also when the price of the model is not known.
WHAT_IS_SENT = (
    "Your questions, the names of columns, products, categories and countries, and calculated "
    "summaries are sent to Anthropic. Rows of your data and customer IDs are not."
)
HISTORY_LENGTH = 4  # Earlier questions that Claude gets for follow-up questions.


def show_copilot(source: Source) -> None:
    selection = choose_selection(source)
    if selection is None:
        return
    dataset = make_dataset(selection)
    state = st.session_state
    context = (source.version, selection.roles, selection.currency)
    if state.get("copilot_context") != context:
        # Old answers describe other data, so they must not stay on the page.
        state["copilot_context"], state["copilot_answers"] = context, []
    st.caption("Answers use the period and filters above, unless your question names others. "
               "Each answer states what it covers.")  # fmt: skip
    client = choose_provider()

    answers: list[Answer] = state["copilot_answers"]
    if not answers:
        with st.container(key="card_examples"):
            st.subheader("Try one of these questions")
            grid = st.columns(2)
            for position, example in enumerate(ai_offline.EXAMPLES):
                if grid[position % 2].button(example, key=f"example-{position}", width="stretch"):
                    state["copilot_question"] = example
    for position, answer in enumerate(answers):
        show_answer(answer, position)
    # The input is always drawn, so that it does not lose its place.
    question = st.chat_input("Ask about your data", max_chars=ai_analyst.MAX_QUESTION_LENGTH)
    question = question or state.pop("copilot_question", None)
    if question:
        history = [
            (a.question, a.text) for a in answers if a.source == "Claude"
        ][-HISTORY_LENGTH:]
        with st.spinner("Calculating..."):
            answer = ai_analyst.answer_question(dataset, question, client, history)
        answers.append(answer)
        count_usage(answer.usage)
        st.rerun()
    if answers and st.button("Clear the conversation"):
        state["copilot_answers"] = []
        st.rerun()


def make_dataset(selection: Selection) -> Dataset:
    """Give the Copilot the complete data and the filters of the toolbar as defaults."""
    period = selection.period
    is_last_year = period is not None and period.comparison == "last_year"
    return Dataset(
        selection.source.name, selection.source.data, selection.data, selection.roles,
        selection.currency, period.chosen if period else None,
        {column: chosen for column, chosen in selection.filters.values.items() if chosen},
        "last_year" if is_last_year else "previous",
    )  # fmt: skip


def count_usage(usage: ai_claude.Usage | None) -> None:
    """Add the cost of one question to the total of this session."""
    if usage:
        write_audit("Claude used", f"{usage.requests} requests")
        state = st.session_state
        state["ai_requests"] = state.get("ai_requests", 0) + usage.requests
        state["ai_cost"] = state.get("ai_cost", 0.0) + (usage.cost or 0.0)


def get_budget() -> float:
    try:
        return max(0.0, float(os.getenv("AI_SESSION_BUDGET_USD") or DEFAULT_BUDGET))
    except ValueError:
        return DEFAULT_BUDGET


def choose_provider(what_is_sent: str = WHAT_IS_SENT):
    """Show the connection status; return a client only if the user agreed to use it."""
    state = st.session_state
    if is_public_demo():
        st.info("**Offline mode.** Fixed rules answer common questions. This public demo sends "
                "nothing to an AI service.")  # fmt: skip
        return None
    if not ai_analyst.is_ai_configured():
        st.info(
            "**Offline mode.** Fixed rules answer common questions, and nothing leaves "
            "this computer. For free-form questions, add a Claude API key; see "
            "docs/AI_SETUP.md."
        )
        return None
    use_claude = st.toggle(
        "Use Claude for answers", key="use_claude", persist_state="session",
        help="Off: fixed rules answer on this computer.",
    )  # fmt: skip
    if not use_claude:
        st.caption("Offline mode. Nothing leaves this computer.")
        return None
    cost, requests = state.get("ai_cost", 0.0), state.get("ai_requests", 0)
    budget = get_budget()
    st.caption(
        f"**Claude is on** ({ai_claude.get_model()}). {what_is_sent} Usage is billed to your "
        f"API account: about \\${cost:.3f} of the \\${budget:.2f} session limit so far, in "
        f"{requests} requests. This is an estimate; the Claude Console has the exact cost."
    )
    if cost >= budget or requests >= MAX_REQUESTS:
        st.warning("The session limit is reached, so the offline rules answer now.")
        return None
    try:
        return ai_claude.create_client()
    except ai_claude.ProviderError as error:
        st.warning(f"{error} The offline rules answer instead.")
        return None


def show_answer(answer: Answer, position: int) -> None:
    with st.chat_message("user", avatar=":material/person:"):
        st.text(answer.question)
    with st.chat_message("assistant", avatar=":material/auto_awesome:"):
        if answer.problem:
            st.warning(answer.problem)
        # "$" would start a formula in Markdown.
        text = answer.text.replace("$", "\\$")
        st.markdown(text) if answer.is_answered else st.info(text)
        if answer.unsupported_numbers:
            st.warning(
                "These numbers in the answer do not appear in any calculation, so do not "
                f"rely on them: {', '.join(answer.unsupported_numbers)}."
            )
        for index, result in enumerate(answer.results):
            show_result(result, f"{position}-{index}")
        notes = [f"Answered by: {answer.source}."]
        if answer.usage:
            notes.append(f"{answer.usage.requests} requests")
            if answer.usage.cost is not None:
                notes[-1] += f", about ${answer.usage.cost:.4f}."
        if answer.source == "Claude":
            notes.append(
                "The app compared the numbers with the calculations. The explanations are "
                "written by AI and can be wrong."
            )
        st.caption(" ".join(notes).replace("$", "\\$"))
        if answer.assumptions:
            lines = "\n".join(f"- {kpi_view.escape(a)}" for a in answer.assumptions)
            st.caption(f"**How the question was read**\n{lines}")


def show_result(result: ToolResult, key: str) -> None:
    """Show a calculation, so the user can check the answer."""
    with st.expander(f"Calculation: {kpi_view.escape(result.title)}"):
        st.caption(f"How: {result.calculation}.")
        if result.chart:
            show_chart(result, key)
        if result.table is not None:
            names = {c: c.replace("_", " ").capitalize() for c in result.table.columns}
            shares = tuple(c for c in names if c.endswith("share"))
            show_table(result.table, names, f"copilot-{key}.csv", shares)
        elif result.values:
            for name, value in result.values.items():
                if name in KPI_NAMES:
                    st.write(f"{KPI_NAMES[name]}: {ai_offline.format_kpi(value, name, None)}")


def show_chart(result: ToolResult, key: str) -> None:
    kind, x, y = result.chart
    kpi = result.arguments.get("kpi", "customers" if x == "customers" else "revenue")
    name = KPI_NAMES.get(kpi, "Value")
    display = (
        percent(name) if kpi == "gross_margin"
        else money(None, name) if kpi in MONEY_KPIS else number(name)
    )  # fmt: skip
    value_format = kpi_view.value_format(display)
    if kind == "line":
        chart = px.line(result.table, x=x, y=y, markers=len(result.table) <= 62,
                        labels={x: "", y: name}, color_discrete_sequence=[CHART_COLOR])  # fmt: skip
        chart.update_yaxes(rangemode="tozero")
        chart.update_traces(hovertemplate=f"%{{x}}<br>%{{y:{value_format}}}<extra></extra>")
    else:
        title = f"Change in {name.lower()}" if x == "change" else name
        chart = px.bar(result.table, x=x, y=y, orientation="h", labels={x: title, y: ""},
                       color_discrete_sequence=[CHART_COLOR])  # fmt: skip
        chart.update_traces(hovertemplate=f"%{{y}}<br>%{{x:{value_format}}}<extra></extra>")
        chart.update_yaxes(type="category", autorange="reversed")
    st.plotly_chart(style_chart(chart, 320), width="stretch", key=f"copilot-chart-{key}",
                    alt=result.title)  # fmt: skip
