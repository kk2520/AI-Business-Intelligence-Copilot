"""Sign-in, the account and the Settings page."""

import os
import time

import streamlit as st

from dashboard.kpi_view import escape
from dashboard.navigation import PAGE_NAMES, get_current_name
from dashboard.selection import Source, use_stored_dataset
from src import accounts, ai_analyst, ai_claude, database
from src.accounts import AccountError, User
from src.app_mode import MAX_DEMO_FILE_MB, is_public_demo

DEFAULT_IDLE_MINUTES = 60


@st.cache_resource
def get_app_engine():
    """One connection pool for the whole server. Errors are not cached."""
    return accounts.create_app_engine()


def get_user() -> User | None:
    """Return the signed-in user, or None when accounts are off."""
    return st.session_state.get("user")


def require_sign_in() -> bool:
    """Return True when the visitor may use the app; otherwise show the sign-in form.

    The session lives in the memory of the server and ends with the browser tab. No
    cookie or token is stored that could be stolen.
    """
    if not accounts.is_enabled():
        return True
    try:
        engine = get_app_engine()
        user = get_user()
        if user is not None:
            user = accounts.refresh_user(engine, user)
            now = time.monotonic()
            if user is None or now - st.session_state["last_active"] > get_idle_seconds():
                forget_session()
                st.info("You were signed out. Sign in again to continue.")
                user = None
            else:
                st.session_state.update(user=user, last_active=now)
    except AccountError as error:
        st.error(str(error))
        return False
    except accounts.SQLAlchemyError:
        st.error("The app database is not available, so nobody can sign in right now.")
        return False
    if user is None:
        show_sign_in(engine)
        return False
    if user.must_change_password:
        st.warning("Choose your own password to continue.")
        show_password_form(engine, user)
        return False
    with st.sidebar:
        st.caption(f"Signed in as **{escape(user.username)}** ({user.role})")
        st.button("Sign out", on_click=sign_out)
    return True


def get_idle_seconds() -> float:
    minutes = os.getenv("APP_IDLE_MINUTES", "")
    return 60 * (int(minutes) if minutes.isdigit() and int(minutes) else DEFAULT_IDLE_MINUTES)


def forget_session() -> None:
    """Remove everything, so that the next person in this tab finds no data."""
    engine = st.session_state.get("db_engine")
    if engine is not None:
        engine.dispose()
    st.session_state.clear()


def sign_out() -> None:
    write_audit("signed out")
    forget_session()


def write_audit(action: str, detail: str = "") -> None:
    """Add a line to the audit log when accounts are on. Never pass dataset contents."""
    user = get_user()
    if user is not None:
        accounts.add_audit(get_app_engine(), user.username, action, detail)


def show_sign_in(engine) -> None:
    with st.container(key="sign_in_box"):
        st.header("AI Business Intelligence Copilot")
        st.caption("Trustworthy figures from your own sales data.")
        with st.form("sign_in"):
            st.subheader("Sign in")
            username = st.text_input("User name", autocomplete="username")
            password = st.text_input("Password", type="password", autocomplete="current-password")
            is_sent = st.form_submit_button("Sign in", type="primary", width="stretch")
            st.caption("An administrator creates the accounts.")
        # Messages belong into the box, next to the form.
        if is_sent:
            sign_in(engine, username, password)


def sign_in(engine, username: str, password: str) -> None:
    try:
        user = accounts.sign_in(engine, username, password)
    except AccountError as error:
        st.error(str(error))
        return
    forget_session()
    st.session_state.update(user=user, last_active=time.monotonic())
    if start_page := get_current_name(accounts.get_start_page(engine, user)):
        st.session_state["go_to"] = start_page
    st.rerun()


def show_password_form(engine, user: User) -> None:
    with st.form("change_password", clear_on_submit=True):
        old = st.text_input("Current password", type="password", autocomplete="current-password")
        new = st.text_input("New password", type="password", autocomplete="new-password",
                            help=f"At least {accounts.MIN_PASSWORD} characters.")  # fmt: skip
        again = st.text_input("Repeat the new password", type="password", autocomplete="new-password")
        if not st.form_submit_button("Change password"):
            return
    if new != again:
        st.error("The new passwords are not the same.")
        return
    try:
        st.session_state["user"] = accounts.change_password(engine, user, old, new)
    except AccountError as error:
        st.error(str(error))
        return
    if user.must_change_password:
        st.rerun()
    st.success("The password is changed. Your other sessions are signed out.")


# --------------------------------------------------------------------------
# Settings page
# --------------------------------------------------------------------------


def show_settings(source: Source | None) -> None:
    user = get_user()
    names = ["Status"]
    if user:
        names += ["My datasets", "My account"]
        if user.is_admin:
            names += ["Users", "Audit log"]
    tabs = dict(zip(names, st.tabs(names, key="settings_tab", on_change="rerun")))
    pages = {
        "Status": show_status, "My datasets": lambda: show_datasets(user, source),
        "My account": lambda: show_account(user),
        "Users": lambda: show_users(user), "Audit log": lambda: show_audit(user),
    }  # fmt: skip
    for name, tab in tabs.items():
        if tab.open:
            # The first tab has cards of its own.
            place = tab if name == "Status" else tab.container(key="card_settings")
            with place:
                try:
                    pages[name]()
                except AccountError as error:
                    st.error(str(error))
                except accounts.SQLAlchemyError:
                    st.error(
                        "The app database did not accept this. If you were saving a large "
                        "dataset, the database may limit the size (MySQL: max_allowed_packet)."
                    )


def show_status() -> None:
    """Show what is configured, without showing any value of a secret."""
    if is_public_demo():
        show_demo_status()
        return
    saved = database.read_settings_from_environment()
    has_mysql = all(saved[k] for k in ("host", "user", "database"))
    is_ai = ai_analyst.is_ai_configured()
    rows = [
        ("Claude", f"Key found, model {ai_claude.get_model()}" if is_ai else "Offline mode",
         "docs/AI_SETUP.md"),
        ("MySQL", "Connected" if "db_settings" in st.session_state
         else "Settings found, not connected" if has_mysql else "Not configured",
         "docs/DATABASE_SETUP.md"),
        ("Accounts", "On" if accounts.is_enabled() else "Off: everybody who can open the app "
         "can use it", "docs/ACCOUNTS.md"),
    ]  # fmt: skip
    with st.container(key="wrap_status"):
        for place, (name, status, guide) in zip(st.columns(len(rows)), rows):
            with place.container(key=f"card_status_{name.lower()}", height="stretch"):
                st.subheader(name)
                st.write(escape(status))
                st.caption(f"Setup: {guide}")
    st.caption(
        "Secrets are read from environment variables or the file .env. The app cannot show or "
        "change them here."
    )
    with st.container(key="card_privacy"):
        st.subheader("Where is my data?")
        st.markdown(
            "- Uploads stay in the memory of this session and are not written to disk.\n"
            "- A dataset is only stored when you press a button: in MySQL, or under My datasets.\n"
            "- Claude only receives data after you switch it on, and then only summaries."
        )


def show_demo_status() -> None:
    with st.container(key="card_demo"):
        st.subheader("Public demo")
        st.markdown(
            "- Databases, accounts and Claude are switched off here. They work when you run the "
            "app yourself.\n"
            f"- Files of up to {MAX_DEMO_FILE_MB} MB can be opened. They stay in the memory of "
            "the server for a while; the app does not write them to disk.\n"
            "- The server belongs to Streamlit and is in the United States. Do not upload "
            "confidential or personal data."
        )


def show_datasets(user: User, source: Source | None) -> None:
    engine = get_app_engine()
    if source is not None:
        with st.form("save_dataset"):
            name = st.text_input("Save the current dataset as", source.name, max_chars=200)
            st.caption("This stores a copy with your conversions and cleaning in the database of "
                       "this app. Only you can open it here.")  # fmt: skip
            if st.form_submit_button("Save", type="primary"):
                notes = accounts.save_dataset(engine, user, name, source.data, source.changes)
                st.success("The dataset is saved.")
                for note in notes:
                    st.caption(escape(note))
    saved = accounts.list_datasets(engine, user)
    if saved.empty:
        st.info("You have no saved datasets.")
        return
    shown = saved.assign(size=(saved["bytes"] / 1e6).round(1))
    st.dataframe(
        shown[["name", "rows", "columns", "size", "created_at"]], hide_index=True, width="stretch",
        column_config={"size": "size (MB)", "created_at": "saved at (UTC)"},
    )  # fmt: skip
    names = {row.id: f"{row.name} ({row.created_at:%Y-%m-%d %H:%M})" for row in saved.itertuples()}
    chosen = st.selectbox("Dataset", list(names), format_func=names.get)
    changes = saved.set_index("id").loc[chosen, "changes"]
    st.caption("Changes before saving: " + (escape("; ".join(changes)) or "none"))
    left, middle, _ = st.columns([1, 1, 2])
    if left.button("Open", type="primary", width="stretch"):
        name, data = accounts.load_dataset(engine, user, chosen)
        use_stored_dataset(name, data)
        st.rerun()
    is_sure = st.checkbox("Yes, delete this saved copy for good", key=f"delete_{chosen}")
    if middle.button("Delete", disabled=not is_sure, width="stretch"):
        accounts.delete_dataset(engine, user, chosen)
        st.rerun()


def show_account(user: User) -> None:
    engine = get_app_engine()
    pages = PAGE_NAMES
    saved = get_current_name(accounts.get_start_page(engine, user))
    chosen = st.selectbox("Page to open after signing in", pages,
                          pages.index(saved) if saved in pages else 0)  # fmt: skip
    if chosen != (saved or pages[0]):
        accounts.save_start_page(engine, user, chosen)
        st.caption("Saved.")
    st.subheader("Change your password")
    show_password_form(engine, user)


def show_users(admin: User) -> None:
    engine = get_app_engine()
    table = accounts.list_users(engine, admin)
    st.dataframe(
        table.drop(columns="id"), hide_index=True, width="stretch",
        column_config={
            "username": "User name", "role": "Role", "is_active": "Can sign in",
            "locked_until": "Locked until (UTC)", "last_login_at": "Last sign-in (UTC)",
            "created_at": "Created (UTC)",
        },
    )  # fmt: skip
    st.caption("Administrators manage accounts. They cannot open the datasets of other people here.")
    with st.form("add_user", clear_on_submit=True):
        st.subheader("Add a user")
        name = st.text_input("User name")
        password = st.text_input("First password", type="password", autocomplete="new-password",
                                 help="It must be changed at the first sign-in.")  # fmt: skip
        role = st.selectbox("Role", accounts.ROLES)
        if st.form_submit_button("Add user"):
            accounts.add_user(engine, admin, name, password, role)
            st.rerun()
    others = table[table["id"] != admin.id].set_index("id")
    if others.empty:
        return
    st.subheader("Change a user")
    chosen = st.selectbox("User", others.index, format_func=others["username"].get)
    with st.form(f"change_user_{chosen}"):
        role = st.selectbox("Role", accounts.ROLES, accounts.ROLES.index(others.loc[chosen, "role"]))
        is_active = st.checkbox("Can sign in", bool(others.loc[chosen, "is_active"]))
        if st.form_submit_button("Save access"):
            accounts.set_access(engine, admin, chosen, role, is_active)
            st.rerun()
    with st.form(f"reset_{chosen}", clear_on_submit=True):
        password = st.text_input("New first password", type="password", autocomplete="new-password")
        if st.form_submit_button("Reset password"):
            accounts.reset_password(engine, admin, chosen, password)
            st.success("The password is reset. The user must change it at the next sign-in.")


def show_audit(admin: User) -> None:
    table = accounts.get_audit_log(get_app_engine(), admin)
    st.caption("The newest 500 entries, in UTC. Contents of datasets are never written here.")
    st.dataframe(table, hide_index=True, width="stretch")
