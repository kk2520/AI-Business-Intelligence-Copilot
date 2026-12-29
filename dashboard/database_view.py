"""The Database page: connect to MySQL, open tables and import the current dataset."""

import pandas as pd
import streamlit as st

from dashboard.auth_view import get_user, write_audit
from dashboard.kpi_view import escape
from dashboard.selection import Source, use_stored_dataset
from src import column_roles, database, db_import
from src.app_mode import DATABASE_BLOCKED, is_public_demo
from src.database import ConnectionSettings, DatabaseError

ROW_LIMITS = [10_000, 50_000, 100_000, 500_000, 1_000_000]


def show_database(source: Source | None) -> None:
    if is_public_demo():
        st.info(DATABASE_BLOCKED)
        return
    user = get_user()
    if user is not None and not user.is_admin:
        # On a shared server, connecting anywhere would let users reach internal systems.
        st.info("Only administrators can connect to a database on this server.")
        return
    settings: ConnectionSettings | None = st.session_state.get("db_settings")
    if settings is None:
        with st.container(key="card_connection"):
            st.subheader("Connect to MySQL")
            show_connection_form()
        return
    status, button = st.columns([4, 1], vertical_alignment="center")
    status.success(f"Connected to **{escape(settings.describe())}** "
                   f"(MySQL {st.session_state['db_version']}).")  # fmt: skip
    button.button("Disconnect", on_click=disconnect, width="stretch")
    if not settings.is_local and not settings.use_tls:
        st.warning("This connection to another computer is not encrypted. Turn on TLS.")

    browse, imports, history = st.tabs(
        ["Browse tables", "Import current dataset", "Import history"],
        key="database_tab", on_change="rerun",
    )  # fmt: skip
    try:
        if browse.open:
            with browse, st.container(key="card_browse"):
                show_tables()
        if imports.open:
            with imports, st.container(key="card_import"):
                show_import(source, settings)
        if history.open:
            with history, st.container(key="card_history"):
                show_history()
    except DatabaseError as error:
        st.error(str(error))


# --------------------------------------------------------------------------
# Connection
# --------------------------------------------------------------------------


def show_connection_form() -> None:
    st.write(
        "Connect to a MySQL database to open its tables here, or to store a dataset. "
        "docs/DATABASE_SETUP.md explains how to install MySQL and create a safe account."
    )
    saved = database.read_settings_from_environment()
    with st.form("database_connection"):
        left, right = st.columns([3, 1])
        host = left.text_input("Host", saved["host"] or "localhost")
        port = right.number_input("Port", 1, 65535, saved["port"])
        name = st.text_input("Database", saved["database"])
        left, right = st.columns(2)
        user = left.text_input("User", saved["user"])
        password = right.text_input(
            "Password", type="password",
            placeholder="Leave empty to use the one from .env" if saved["password"] else "",
        )  # fmt: skip
        use_tls = st.checkbox(
            "Use an encrypted connection (TLS)", saved["use_tls"],
            help="Needed for servers on another computer. The certificate is checked.",
        )
        st.caption(
            "The password stays in the memory of this session. It is not saved or shown. "
            "Tables are read through a read-only connection."
        )
        if not st.form_submit_button("Connect", type="primary"):
            return
    # The saved password only goes to the server it was saved for.
    is_saved_server = (host.strip(), int(port), user.strip()) == (
        saved["host"], saved["port"], saved["user"],
    )  # fmt: skip
    settings = ConnectionSettings(
        host.strip(), user.strip(), password or (saved["password"] if is_saved_server else ""),
        name.strip(), int(port), use_tls,
    )  # fmt: skip
    try:
        with st.spinner("Connecting..."):
            engine = database.create_mysql_engine(settings)
            version = database.check_connection(engine)
    except DatabaseError as error:
        st.error(str(error))
        return
    write_audit("database connected", settings.describe())
    st.session_state.update(db_settings=settings, db_engine=engine, db_version=version)
    st.rerun()


def disconnect() -> None:
    engine = st.session_state.pop("db_engine", None)
    if engine is not None:
        engine.dispose()
    for key in ("db_settings", "db_version"):
        st.session_state.pop(key, None)


# --------------------------------------------------------------------------
# Tabs
# --------------------------------------------------------------------------


def show_tables() -> None:
    engine = st.session_state["db_engine"]
    tables = database.list_tables(engine)
    tables = tables[tables["name"] != db_import.LOG_TABLE]
    if tables.empty:
        st.info("This database has no tables yet. You can import the current dataset.")
        return
    name = st.selectbox("Table or view", tables["name"], key="db_table")
    info = database.describe_table(engine, name)
    st.dataframe(
        info.columns, width="stretch", hide_index=True,
        column_config={"primary_key": "primary key"},
    )  # fmt: skip
    left, right = st.columns(2)
    for place, title, table in (
        (left, "Indexes", info.indexes), (right, "Links to other tables", info.foreign_keys),
    ):  # fmt: skip
        place.markdown(f"**{title}**")
        if table.empty:
            place.caption("None.")
        else:
            place.dataframe(table, width="stretch", hide_index=True)

    if st.button("Show the first 50 rows"):
        st.dataframe(database.load_table(engine, name, 50).data, width="stretch", hide_index=True)

    st.subheader("Analyse this table")
    limit = st.select_slider("Most rows to load", ROW_LIMITS, value=100_000, key="db_limit",
                             format_func=lambda n: f"{n:,}")  # fmt: skip
    chosen = st.multiselect("Columns", info.columns["column"], placeholder="All columns",
                            key=f"db_columns_{name}")  # fmt: skip
    if st.button("Open for analysis", type="primary"):
        open_table(engine, name, limit, chosen)
    for message in st.session_state.pop("db_messages", []):
        st.info(message)


def open_table(engine, name: str, limit: int, columns: list[str]) -> None:
    progress = st.progress(0.0, "Reading...")
    loaded = database.load_table(
        engine, name, limit, columns,
        lambda rows: progress.progress(min(rows / limit, 1.0), f"{rows:,} rows read"),
    )  # fmt: skip
    messages = [f"{len(loaded.data):,} rows of '{name}' are open. All pages now use them.",
                *loaded.notes]  # fmt: skip
    if not loaded.is_complete:
        total = database.count_rows(engine, name)
        messages.insert(
            1,
            f"The table has {total:,} rows, so totals are not complete. The database chose "
            "which rows came first. Load more rows, or summarise the table with SQL Copilot.",
        )
    label = f"MySQL table {name}"
    if not loaded.is_complete:
        label += f" (first {limit:,} rows)"
    use_stored_dataset(label, loaded.data)
    st.session_state["db_messages"] = messages
    st.rerun()


def show_import(source: Source | None, settings: ConnectionSettings) -> None:
    if source is None:
        st.info("Open a dataset first. The import then stores it as a new table.")
        return
    df = source.data
    plans = db_import.plan_import(df)
    st.write(
        f"**{escape(source.name)}**, {len(df):,} rows, with the conversions and cleaning "
        "you applied. This creates a table in your database; your file does not change."
    )
    st.dataframe(
        pd.DataFrame(
            {"Column": [p.source for p in plans], "Name in the database": [p.name for p in plans],
             "Type": [p.type_name for p in plans], "Has gaps": [p.has_missing for p in plans]}
        ),
        width="stretch", hide_index=True,
    )  # fmt: skip
    issues = db_import.check_before_import(df, plans)
    if issues:
        st.warning("**Check before importing**\n" + "\n".join(f"- {escape(i)}" for i in issues))

    found = column_roles.suggest_roles(df)
    roles = column_roles.build_roles({role: s.columns for role, s in found.items()})
    suggestions = {s.column: s.reason for s in db_import.recommend_indexes(df, plans, roles)}
    table = st.text_input("Table name", db_import.suggest_table_name(source.name), key="db_name")
    indexes = st.multiselect(
        "Indexes to create", list(suggestions), list(suggestions), key=f"db_indexes_{source.version}",
        help="An index makes filters on a column faster, but the import and later changes slower.",
    )  # fmt: skip
    for column in suggestions:
        st.caption(f"{escape(column)}: {suggestions[column]}")
    replace = st.checkbox(
        "Replace the table if this app created it earlier",
        help="Other tables are never replaced.",
    )
    if st.button("Import into MySQL", type="primary"):
        run_import(source, settings, table, plans, indexes, replace)


def run_import(source, settings, table, plans, indexes, replace) -> None:
    df = source.data
    # Only this action needs a connection that can write.
    engine = database.create_mysql_engine(settings, read_only=False)
    progress = st.progress(0.0, "Importing...")
    try:
        result = db_import.import_dataset(
            engine, df, table.strip(), plans, source.name, source.changes, indexes, replace,
            lambda rows: progress.progress(rows / len(df), f"{rows:,} of {len(df):,} rows"),
        )  # fmt: skip
    finally:
        engine.dispose()
        progress.empty()
    write_audit("database import", f"{result.rows} rows to {result.table}")
    st.success(
        f"{result.rows:,} rows are stored in '{result.table}' ({result.seconds:.1f} seconds). "
        "The number of rows was checked in the database."
    )


def show_history() -> None:
    history = db_import.get_import_history(st.session_state["db_engine"])
    if history.empty:
        st.info("This app has not imported anything into this database.")
        return
    st.caption("Times are in UTC.")
    st.dataframe(history.drop(columns=["lineage"]), width="stretch", hide_index=True)
    chosen = st.selectbox(
        "Show where the columns came from", history["id"],
        format_func=lambda i: f"{i}: {history.set_index('id').loc[i, 'table_name']}",
    )  # fmt: skip
    st.json(history.set_index("id").loc[chosen, "lineage"], expanded=2)
