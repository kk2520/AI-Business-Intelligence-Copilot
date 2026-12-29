"""The SQL Copilot page: from a question to reviewed, read-only SQL."""

import re
from datetime import date

import pandas as pd
import plotly.express as px
import streamlit as st

from dashboard.auth_view import write_audit
from dashboard.chart_style import CHART_COLOR, style_chart
from dashboard.copilot_view import choose_provider, count_usage
from dashboard.kpi_view import escape
from dashboard.selection import Source, show_table, use_stored_dataset
from src import ai_claude, column_roles, database, kpis, sql_writer
from src.ai_offline import NotUnderstood
from src.app_mode import DEMO_SQL_SECONDS, is_public_demo
from src.database import DatabaseError
from src.sql_guard import SafeQuery, UnsafeSqlError, check_sql
from src.sql_runner import Backend, DatasetBackend, MySqlBackend, QueryResult
from src.sql_writer import Draft, SqlContext

ROW_LIMIT = 10_000
TIMEOUT = 30  # Seconds
DATASET = "Current dataset"
DATABASE = "Connected MySQL database"
MAX_BARS = 30


def get_timeout() -> int:
    return DEMO_SQL_SECONDS if is_public_demo() else TIMEOUT


def show_sql_copilot(source: Source | None) -> None:
    places = [DATASET] if source is not None and len(source.data) else []
    places += [DATABASE] if "db_engine" in st.session_state and not is_public_demo() else []
    if not places:
        st.info(
            "Open a dataset to use SQL Copilot." if is_public_demo()
            else "Open a dataset, or connect to MySQL on the Database page, to use SQL Copilot."
        )  # fmt: skip
        return
    st.caption("Ask a question, read the SQL, then run it. Nothing runs before you press **Run**. "
               "Queries use the complete data, not the filters of the analysis pages.")  # fmt: skip
    place = st.radio("Query", places, horizontal=True, key="sql_place")
    try:
        with st.spinner("Preparing the tables..."):
            backend = get_backend(place, source)
        table = choose_table(backend)
        if table is None:
            st.info("This database has no tables yet.")
            return
        show_schema(backend)
        ask(backend, table, place, source)
    except DatabaseError as error:
        st.error(str(error))


def get_backend(place: str, source: Source | None) -> Backend:
    """Return the place to query; copying the dataset happens once per version."""
    key = source.version if place == DATASET else id(st.session_state["db_engine"])
    saved = st.session_state.get("sql_backend")
    if saved is None or saved[0] != (place, key):
        backend = (
            DatasetBackend(source.data) if place == DATASET
            else MySqlBackend(st.session_state["db_engine"])
        )  # fmt: skip
        saved = ((place, key), backend)
        st.session_state["sql_backend"] = saved
        for name in ("sql_draft", "sql_text", "sql_result"):
            st.session_state.pop(name, None)
    return saved[1]


def choose_table(backend: Backend) -> str | None:
    tables = list(backend.schema.tables)
    if len(tables) <= 1:
        return tables[0] if tables else None
    return st.selectbox("Main table for the question", tables, key="sql_table")


def show_schema(backend: Backend) -> None:
    schema = backend.schema
    with st.expander("Tables and columns you can use"):
        if st.session_state["sql_place"] == DATABASE and st.button("Refresh"):
            st.session_state.pop("sql_backend", None)
            st.rerun()
        rows = [
            {"Table": table, "Column": column, "Type": kind}
            for table, columns in schema.tables.items() for column, kind in columns.items()
        ]  # fmt: skip
        st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)
        if schema.links:
            st.write("**Links:** " + escape("; ".join(schema.links)))
        if not schema.is_complete:
            st.caption(f"Only the first {len(schema.tables)} tables are available here.")


def ask(backend: Backend, table: str, place: str, source: Source | None) -> None:
    client = choose_provider(
        "Your questions and the names and types of tables and columns are sent to Anthropic. "
        "No values from your data are."
    )
    with st.container(key="card_sql_question"):
        st.subheader("1. Ask")
        show_question_form(backend, table, place, source, client)
    with st.container(key="card_sql_text"):
        st.subheader("2. Review and run")
        query = review(backend)
    # A result stays visible next to the SQL it came from.
    if query is not None and "sql_result" in st.session_state:
        with st.container(key="card_sql_result"):
            show_saved_result(query, place)


def show_question_form(
    backend: Backend, table: str, place: str, source: Source | None, client
) -> None:
    examples = st.selectbox("Examples", sql_writer.EXAMPLES, index=None, key="sql_example",
                            placeholder="Choose an example or type your own question below")  # fmt: skip
    with st.form("sql_question"):
        # The key changes with the example, so that the example fills the field.
        question = st.text_input("Your question", examples or "", max_chars=500,
                                 key=f"sql_question_{examples}")  # fmt: skip
        is_asked = st.form_submit_button("Write SQL", type="primary")
    if is_asked and question.strip():
        with st.spinner("Writing SQL..."):
            draft = write(backend, table, place, source, question.strip(), client)
        st.session_state["sql_draft"] = draft
        st.session_state["sql_text"] = draft.sql
        st.session_state.pop("sql_result", None)


def review(backend: Backend) -> SafeQuery | None:
    """Show the SQL, check it and run it on request; return the checked query."""
    draft: Draft | None = st.session_state.get("sql_draft")
    if draft:
        show_draft(draft)
    sql = st.text_area("SQL (you can change it, or write your own)", key="sql_text", height=230)
    if not sql.strip():
        return None
    try:
        query = check_sql(sql, list(backend.schema.tables), backend.dialect)
    except UnsafeSqlError as error:
        st.error(f"This SQL cannot run. {error}")
        return None
    st.caption(
        f"Checked: one read-only query on {escape(', '.join(query.tables) or 'no table')}. "
        f"It returns at most {ROW_LIMIT:,} rows and stops after {get_timeout()} seconds."
    )
    if st.button("Run", type="primary"):
        st.session_state.pop("sql_result", None)
        with st.spinner("Running..."):
            result = backend.run(query, ROW_LIMIT, get_timeout())
        st.session_state["sql_result"] = (query.sql, result)
        write_audit("SQL query run", f"on {', '.join(query.tables)}")
    return query


def show_saved_result(query: SafeQuery, place: str) -> None:
    ran, result = st.session_state["sql_result"]
    st.subheader("3. Result")
    if ran != query.sql:
        st.caption("The SQL changed after this result. Run it again to update the result.")
    show_result(result, place)


def write(backend, table, place, source, question, client) -> Draft:
    """Return a draft from Claude, or from the templates when Claude is off or fails."""
    problem = ""
    if client is not None:
        try:
            draft = sql_writer.write_with_claude(client, backend.schema, backend.dialect, question)
        except ai_claude.ProviderError as error:
            problem = f"{error} The offline templates were used instead."
        else:
            count_usage(draft.usage)
            return draft
    try:
        context = get_context(backend, table, place, source)
        draft = sql_writer.write_offline(context, question)
    except NotUnderstood as error:
        return Draft("", str(error), "Offline templates", problem=problem)
    return Draft(draft.sql, draft.explanation, draft.source, draft.assumptions, problem)


def get_context(backend: Backend, table: str, place: str, source: Source | None) -> SqlContext:
    """Find the roles of the columns, which the templates need."""
    if place == DATASET:
        names = {plan.source: plan.name for plan in backend.plans}
        df = source.data.rename(columns=names)
    else:
        # A part of the table is enough to recognise the columns.
        df = database.load_table(st.session_state["db_engine"], table, 2_000).data
    found = column_roles.suggest_roles(df)
    roles = column_roles.build_roles({role: s.columns for role, s in found.items()})
    currencies = {column_roles.get_currency(c) for c in roles.amount or roles.unit_price}
    options, span = {}, None
    if place == DATASET:
        columns = {d: getattr(roles, d) for d in ("country", "category", "product")}
        options = {d: kpis.get_filter_options(df[c]) for d, c in columns.items() if c}
        span = kpis.get_date_span(df[roles.date]) if roles.date else None
    elif roles.date:
        span = get_span(backend, table, roles.date)
    currency = min((c for c in currencies if c), default=None)
    return SqlContext(backend.dialect, table, roles, currency, span, options)


def get_span(backend: Backend, table: str, column: str) -> tuple[date, date] | None:
    name, place = (f"`{part.replace('`', '``')}`" for part in (column, table))
    query = check_sql(
        f"SELECT MIN({name}) AS first, MAX({name}) AS last FROM {place}",
        list(backend.schema.tables), backend.dialect,
    )  # fmt: skip
    first, last = backend.run(query, 1, get_timeout()).data.iloc[0]
    return None if pd.isna(first) else (pd.Timestamp(first).date(), pd.Timestamp(last).date())


def show_draft(draft: Draft) -> None:
    if draft.problem:
        st.warning(draft.problem)
    if not draft.sql:
        st.info(draft.explanation)
        return
    st.markdown(f"**What it does:** {escape(draft.explanation)}")
    if draft.assumptions:
        st.markdown("\n".join(f"- {escape(a)}" for a in draft.assumptions))
    note = f"Written by: {draft.source}."
    if draft.usage and draft.usage.cost is not None:
        note += f" About \\${draft.usage.cost:.4f}."
    if draft.source == "Claude":
        note += " AI can make mistakes, so check that the SQL answers your question."
    st.caption(note)


def show_result(result: QueryResult, place: str) -> None:
    data = result.data
    if data.empty:
        st.info("The query worked, but no rows match.")
        return
    st.write(escape(describe_result(data)))
    if not result.is_complete:
        st.warning(f"Only the first {ROW_LIMIT:,} rows are shown. Add a filter or a summary.")
    for note in result.notes:
        st.caption(escape(note))
    if len(data) > 1:
        show_chart(data)
    show_table(data, {c: c for c in data.columns}, "query_result.csv")
    st.caption(f"{len(data):,} rows in {result.seconds:.2f} seconds.")
    if st.button("Analyse this result as a dataset"):
        use_stored_dataset(f"SQL result ({place.lower()})", data)
        st.rerun()


def describe_result(data: pd.DataFrame) -> str:
    """Return one sentence with facts from the result."""
    numbers = [c for c in data.columns if pd.api.types.is_numeric_dtype(data[c])]
    if len(data) == 1:
        parts = [f"{c}: {format_cell(data[c].iloc[0])}" for c in data.columns[:6]]
        return "; ".join(parts) + "."
    if not numbers or data.columns[0] == numbers[-1] or data[numbers[-1]].isna().all():
        return f"The query returned {len(data):,} rows."
    label, value = data.columns[0], numbers[-1]
    high, low = data.loc[data[value].idxmax()], data.loc[data[value].idxmin()]
    names = [format_cell(r[label]) if isinstance(r[label], pd.Timestamp) else format_code(r[label])
             for r in (high, low)]  # fmt: skip
    return (
        f"The highest {value} is {format_cell(high[value])} ({label} {names[0]}); "
        f"the lowest is {format_cell(low[value])} ({label} {names[1]})."
    )


def format_cell(value: object) -> str:
    if pd.isna(value):
        return "missing"
    if isinstance(value, pd.Timestamp):
        return f"{value:%Y-%m-%d}"
    if isinstance(value, str) or not pd.api.types.is_number(value):
        return str(value)
    return f"{value:,.0f}" if float(value).is_integer() else f"{value:,.4g}" if abs(value) < 1 \
        else f"{value:,.2f}"  # fmt: skip


def show_chart(data: pd.DataFrame) -> None:
    """Draw the last number column against the first column, when that makes sense."""
    label = data.columns[0]
    numbers = [c for c in data.columns[1:] if pd.api.types.is_numeric_dtype(data[c])]
    if not numbers or data[label].duplicated().any():
        return
    value = numbers[-1]
    is_time = pd.api.types.is_datetime64_any_dtype(data[label]) or all(
        re.fullmatch(r"\d{4}(-(\d{2}|Q\d)(-\d{2})?)?", str(v)) for v in data[label]
    )
    if is_time:
        shown = data.sort_values(label)
        chart = px.line(shown, x=label, y=value, markers=len(data) <= 62,
                        color_discrete_sequence=[CHART_COLOR])  # fmt: skip
        if not pd.api.types.is_datetime64_any_dtype(data[label]):
            chart.update_xaxes(type="category", tickangle=0, nticks=12)
        chart.update_yaxes(rangemode="tozero")
    else:
        shown = data.head(MAX_BARS)
        if len(data) > MAX_BARS:
            st.caption(f"The chart shows the first {MAX_BARS} of {len(data):,} rows.")
        shown = shown.assign(**{label: shown[label].map(format_code)})
        chart = px.bar(shown, x=value, y=label, orientation="h",
                       color_discrete_sequence=[CHART_COLOR])  # fmt: skip
        chart.update_yaxes(type="category", autorange="reversed")
    chart.update_layout(height=max(320, 24 * len(shown)) if not is_time else 320)
    st.plotly_chart(style_chart(chart), width="stretch", key="sql_chart",
                    alt=f"{value} by {label}")  # fmt: skip


def format_code(value: object) -> str:
    """Show a numeric ID such as 18102.0 as 18102."""
    is_whole = isinstance(value, float) and value.is_integer()
    return str(int(value)) if is_whole else str(value)
