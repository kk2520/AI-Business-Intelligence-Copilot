"""Users, sign-in, roles, saved datasets and the audit log.

Accounts are optional: they are on when APP_AUTH_ENABLED is set. Every function that
touches a dataset needs the ID of the user and only ever finds that user's own rows.
"""

import hashlib
import hmac
import json
import os
import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path

import pandas as pd
from dotenv import load_dotenv
from sqlalchemy import (
    Boolean, Column, DateTime, Engine, ForeignKey, Integer, LargeBinary, MetaData, String,
    Table, Text, create_engine, delete, event, func, insert, select, update,
)  # fmt: skip
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from src.app_mode import is_public_demo

ROOT = Path(__file__).resolve().parent.parent
ROLES = ("user", "admin")
MIN_PASSWORD, MAX_PASSWORD = 12, 128
MAX_FAILURES = 5
LOCK_TIME = timedelta(minutes=15)
MAX_DATASETS = 20
MAX_DATASET_BYTES = 200_000_000
# scrypt settings recommended by OWASP: 32 MB of memory for each attempt.
SCRYPT = {"n": 2**15, "r": 8, "p": 3}
_COMMON = ("password", "123456", "qwerty", "letmein", "welcome", "admin")
_OFF = {"", "0", "false", "no", "off"}

metadata = MetaData()
users = Table(
    "app_users", metadata,
    Column("id", Integer, primary_key=True),
    Column("username", String(50), unique=True, nullable=False),
    Column("password_hash", String(255), nullable=False),
    Column("role", String(20), nullable=False),
    Column("is_active", Boolean, nullable=False, default=True),
    Column("must_change_password", Boolean, nullable=False, default=False),
    Column("failures", Integer, nullable=False, default=0),
    Column("locked_until", DateTime),
    # Goes up when a password changes or access ends, which signs out open sessions.
    Column("session_version", Integer, nullable=False, default=1),
    Column("preferences", Text, nullable=False, default="{}"),
    Column("created_at", DateTime, nullable=False),
    Column("last_login_at", DateTime),
)  # fmt: skip
datasets = Table(
    "app_datasets", metadata,
    Column("id", Integer, primary_key=True),
    Column("user_id", ForeignKey("app_users.id"), nullable=False, index=True),
    Column("name", String(200), nullable=False),
    Column("rows", Integer, nullable=False),
    Column("columns", Integer, nullable=False),
    Column("bytes", Integer, nullable=False),
    Column("changes", Text, nullable=False),
    Column("created_at", DateTime, nullable=False),
    # The length makes MySQL choose LONGBLOB instead of 64 kB.
    Column("content", LargeBinary(length=2**32 - 1), nullable=False),
)  # fmt: skip
audit_log = Table(
    "app_audit_log", metadata,
    Column("id", Integer, primary_key=True),
    Column("at", DateTime, nullable=False),
    # A name instead of a link, so that entries outlive the account.
    Column("username", String(50), nullable=False),
    Column("action", String(50), nullable=False),
    Column("detail", String(300), nullable=False),
)  # fmt: skip


class AccountError(Exception):
    """A problem with an account or a saved dataset. The message is safe to show."""


@dataclass(frozen=True)
class User:
    id: int
    username: str
    role: str
    session_version: int
    must_change_password: bool

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


def is_production() -> bool:
    """Return True on a server that other people can reach (APP_ENV=production)."""
    load_dotenv()
    return os.getenv("APP_ENV", "").strip().lower() == "production"


def is_enabled() -> bool:
    """Return True when users must sign in. An unclear value counts as "on".

    In production, accounts cannot be switched off.
    """
    if is_production():
        return True
    return os.getenv("APP_AUTH_ENABLED", "").strip().lower() not in _OFF


def create_app_engine(url: str | None = None) -> Engine:
    """Open the app's own database and create missing tables.

    Raises:
        AccountError: If it cannot be opened. Nobody may enter without it.
    """
    if is_public_demo():
        # Also reached when accounts are switched on by mistake: then nobody gets in.
        raise AccountError("Accounts are not available in the public demo.")
    load_dotenv()
    url = url or os.getenv("APP_DATABASE_URL")
    if is_production():
        _check_production_url(url)
    try:
        if not url:
            folder = ROOT / "data" / "app"
            folder.mkdir(parents=True, exist_ok=True)
            url = f"sqlite:///{(folder / 'app.db').as_posix()}"
        engine = create_engine(url, pool_pre_ping=True, hide_parameters=True)
        if engine.dialect.name == "sqlite":
            # Without this, SQLite ignores the links between tables.
            event.listen(engine, "connect", lambda c, _: c.execute("PRAGMA foreign_keys = ON"))
        metadata.create_all(engine)
    except (SQLAlchemyError, OSError, ImportError) as error:
        raise AccountError("The app database could not be opened. Check APP_DATABASE_URL.") from error
    return engine


def _check_production_url(url: str | None) -> None:
    if not url:
        # A file inside a container disappears with every restart.
        raise AccountError("In production, APP_DATABASE_URL must be set.")
    try:
        parts = make_url(url)
    except SQLAlchemyError as error:
        raise AccountError("APP_DATABASE_URL is not valid.") from error
    is_local = parts.host in (None, "localhost", "127.0.0.1")
    if parts.get_backend_name() == "mysql" and not is_local and "ssl_ca" not in parts.query:
        raise AccountError("In production, APP_DATABASE_URL needs ssl_ca, so that it is encrypted.")


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


# --------------------------------------------------------------------------
# Passwords
# --------------------------------------------------------------------------


def hash_password(password: str) -> str:
    """Return a salted scrypt hash together with its settings."""
    salt = secrets.token_bytes(16)
    n, r, p = SCRYPT["n"], SCRYPT["r"], SCRYPT["p"]
    return f"scrypt${n}${r}${p}${salt.hex()}${_scrypt(password, salt, n, r, p).hex()}"


def verify_password(password: str, stored: str) -> bool:
    _, n, r, p, salt, expected = stored.split("$")
    if len(password) > MAX_PASSWORD:
        return False
    actual = _scrypt(password, bytes.fromhex(salt), int(n), int(r), int(p))
    return hmac.compare_digest(actual, bytes.fromhex(expected))


def _scrypt(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, maxmem=256 * n * r, dklen=32)


def check_password_rules(password: str, username: str) -> None:
    """Raises AccountError when a new password is too weak."""
    if not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
        raise AccountError(f"Use a password of {MIN_PASSWORD} to {MAX_PASSWORD} characters.")
    lowered = password.lower()
    if username.lower() in lowered:
        raise AccountError("The password must not contain the user name.")
    if len(set(password)) < 5 or any(re.sub(r"[\d\W_]+", "", lowered) == w for w in _COMMON):
        raise AccountError("This password is too easy to guess.")


# --------------------------------------------------------------------------
# Users
# --------------------------------------------------------------------------


def create_user(
    engine: Engine, username: str, password: str, role: str = "user",
    must_change_password: bool = False,
) -> int:
    username = username.strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9._@-]{2,49}", username):
        raise AccountError("Use a user name of 3 to 50 letters, digits or . _ @ -")
    if role not in ROLES:
        raise AccountError("Unknown role.")
    check_password_rules(password, username)
    row = {"username": username, "password_hash": hash_password(password), "role": role,
           "created_at": _now(), "must_change_password": must_change_password}  # fmt: skip
    try:
        with engine.begin() as connection:
            return connection.execute(insert(users).values(**row)).inserted_primary_key[0]
    except IntegrityError as error:
        raise AccountError("That user name is taken.") from error


# Checked for unknown names, so that they take as long as known ones.
_dummy_hash = ""


def sign_in(engine: Engine, username: str, password: str) -> User:
    """Return the user, or raise the same error for every kind of failure."""
    global _dummy_hash
    username = username.strip().lower()[:50]
    failed = AccountError(
        "The user name or password is wrong, or the account is locked. After "
        f"{MAX_FAILURES} mistakes, wait {LOCK_TIME.seconds // 60} minutes."
    )
    with engine.connect() as connection:
        row = connection.execute(select(users).where(users.c.username == username)).first()
    if row is None:
        _dummy_hash = _dummy_hash or hash_password(secrets.token_hex())
        verify_password(password, _dummy_hash)
        add_audit(engine, username, "sign-in failed", "unknown user name")
        raise failed
    is_right = verify_password(password, row.password_hash)
    is_locked = row.locked_until is not None and row.locked_until > _now()
    if is_locked or not row.is_active or not is_right:
        reason = "locked" if is_locked else "deactivated" if not row.is_active else "wrong password"
        if reason == "wrong password":
            _count_failure(engine, row.id)
        add_audit(engine, username, "sign-in failed", reason)
        raise failed
    with engine.begin() as connection:
        connection.execute(
            update(users).where(users.c.id == row.id)
            .values(failures=0, locked_until=None, last_login_at=_now())
        )  # fmt: skip
    add_audit(engine, username, "signed in")
    return _to_user(row)


def _count_failure(engine: Engine, user_id: int) -> None:
    with engine.begin() as connection:
        # The database adds one itself, so parallel attempts are all counted.
        connection.execute(
            update(users).where(users.c.id == user_id).values(failures=users.c.failures + 1)
        )
        connection.execute(
            update(users).where(users.c.id == user_id, users.c.failures >= MAX_FAILURES)
            .values(failures=0, locked_until=_now() + LOCK_TIME)
        )  # fmt: skip


def _to_user(row) -> User:
    return User(row.id, row.username, row.role, row.session_version, row.must_change_password)


def refresh_user(engine: Engine, user: User) -> User | None:
    """Return the current state of a signed-in user, or None when access has ended."""
    with engine.connect() as connection:
        row = connection.execute(select(users).where(users.c.id == user.id)).first()
    if row is None or not row.is_active or row.session_version != user.session_version:
        return None
    return _to_user(row)


def change_password(engine: Engine, user: User, old: str, new: str) -> User:
    """Change the own password. Other open sessions of this user are signed out."""
    with engine.connect() as connection:
        stored = connection.execute(
            select(users.c.password_hash).where(users.c.id == user.id)
        ).scalar_one()
    if not verify_password(old, stored):
        _count_failure(engine, user.id)
        raise AccountError("The current password is wrong.")
    if old == new:
        raise AccountError("Choose a password that differs from the current one.")
    _set_password(engine, user.id, user.username, new, must_change=False)
    add_audit(engine, user.username, "password changed")
    with engine.connect() as connection:
        return _to_user(connection.execute(select(users).where(users.c.id == user.id)).one())


def _set_password(engine, user_id: int, username: str, password: str, must_change: bool) -> None:
    check_password_rules(password, username)
    with engine.begin() as connection:
        connection.execute(
            update(users).where(users.c.id == user_id)
            .values(password_hash=hash_password(password), must_change_password=must_change,
                    session_version=users.c.session_version + 1, failures=0, locked_until=None)
        )  # fmt: skip


def get_start_page(engine: Engine, user: User) -> str | None:
    """Return the page that this user wants to see first."""
    with engine.connect() as connection:
        query = select(users.c.preferences).where(users.c.id == user.id)
        return json.loads(connection.execute(query).scalar_one()).get("start_page")


def save_start_page(engine: Engine, user: User, page: str) -> None:
    preferences = json.dumps({"start_page": page})
    with engine.begin() as connection:
        connection.execute(update(users).where(users.c.id == user.id).values(preferences=preferences))


# --------------------------------------------------------------------------
# Administration
# --------------------------------------------------------------------------


def _require_admin(engine: Engine, admin: User) -> None:
    """The role is read again, because it may have changed since the sign-in."""
    current = refresh_user(engine, admin)
    if current is None or not current.is_admin:
        raise AccountError("Only an administrator can do this.")


def list_users(engine: Engine, admin: User) -> pd.DataFrame:
    _require_admin(engine, admin)
    shown = [users.c[c] for c in ("id", "username", "role", "is_active", "locked_until",
                                  "last_login_at", "created_at")]  # fmt: skip
    with engine.connect() as connection:
        rows = connection.execute(select(*shown).order_by(users.c.username)).mappings().all()
    return pd.DataFrame(rows)


def add_user(engine: Engine, admin: User, username: str, password: str, role: str) -> None:
    """Create an account with a first password that must be changed at the first sign-in."""
    _require_admin(engine, admin)
    create_user(engine, username, password, role, must_change_password=True)
    add_audit(engine, admin.username, "user created", f"{username.strip().lower()} as {role}")


def reset_password(engine: Engine, admin: User, user_id: int, password: str) -> None:
    _require_admin(engine, admin)
    username = _get_username(engine, user_id)
    _set_password(engine, user_id, username, password, must_change=True)
    add_audit(engine, admin.username, "password reset", username)


def set_access(engine: Engine, admin: User, user_id: int, role: str, is_active: bool) -> None:
    """Change the role or switch an account off. The person is signed out."""
    _require_admin(engine, admin)
    if role not in ROLES:
        raise AccountError("Unknown role.")
    if user_id == admin.id:
        # This also guarantees that at least one active administrator is left.
        raise AccountError("You cannot change your own access.")
    username = _get_username(engine, user_id)
    with engine.begin() as connection:
        connection.execute(
            update(users).where(users.c.id == user_id)
            .values(role=role, is_active=is_active, session_version=users.c.session_version + 1)
        )  # fmt: skip
    state = "active" if is_active else "deactivated"
    add_audit(engine, admin.username, "access changed", f"{username}: {role}, {state}")


def _get_username(engine: Engine, user_id: int) -> str:
    with engine.connect() as connection:
        name = connection.execute(select(users.c.username).where(users.c.id == user_id)).scalar()
    if name is None:
        raise AccountError("That user does not exist.")
    return name


def add_audit(engine: Engine, username: str, action: str, detail: str = "") -> None:
    """Write down who did what. Never pass passwords or contents of a dataset."""
    with engine.begin() as connection:
        connection.execute(
            insert(audit_log).values(at=_now(), username=username[:50], action=action[:50],
                                     detail=detail[:300])
        )  # fmt: skip


def get_audit_log(engine: Engine, admin: User, limit: int = 500) -> pd.DataFrame:
    _require_admin(engine, admin)
    with engine.connect() as connection:
        query = select(audit_log).order_by(audit_log.c.id.desc()).limit(limit)
        rows = connection.execute(query).mappings().all()
    return pd.DataFrame(rows, columns=[c.name for c in audit_log.columns]).drop(columns="id")


# --------------------------------------------------------------------------
# Saved datasets: every query contains the ID of the user
# --------------------------------------------------------------------------


def save_dataset(
    engine: Engine, user: User, name: str, df: pd.DataFrame, changes: tuple[str, ...] = ()
) -> list[str]:
    """Store a dataset for this user and return notes about what is stored differently."""
    name = name.strip()[:200]
    if not name:
        raise AccountError("Enter a name.")
    content, notes = _to_parquet(df)
    if len(content) > MAX_DATASET_BYTES:
        raise AccountError(f"This dataset is larger than {MAX_DATASET_BYTES // 10**6} MB.")
    with engine.begin() as connection:
        count = connection.execute(
            select(func.count()).select_from(datasets).where(datasets.c.user_id == user.id)
        ).scalar()
        if count >= MAX_DATASETS:
            raise AccountError(f"You can save {MAX_DATASETS} datasets. Delete one first.")
        connection.execute(
            insert(datasets).values(
                user_id=user.id, name=name, rows=len(df), columns=len(df.columns),
                bytes=len(content), changes=json.dumps(list(changes)), created_at=_now(),
                content=content,
            )
        )  # fmt: skip
    add_audit(engine, user.username, "dataset saved", f"{len(df)} rows")
    return notes


def _to_parquet(df: pd.DataFrame) -> tuple[bytes, list[str]]:
    """Parquet holds data only. Unlike pickle, opening it can never run code."""
    from src.db_import import to_text

    stored, notes = df.reset_index(drop=True).copy(), []
    stored.columns = [str(c) for c in stored.columns]
    for column in stored.columns[[pd.api.types.is_object_dtype(t) for t in stored.dtypes]]:
        kind = pd.api.types.infer_dtype(stored[column], skipna=True)
        if kind not in ("string", "empty"):
            notes.append(f"{column} holds mixed values and is saved as text.")
        stored[column] = stored[column].map(to_text, na_action="ignore").astype("str")
    output = BytesIO()
    stored.to_parquet(output, index=False)
    return output.getvalue(), notes


def list_datasets(engine: Engine, user: User) -> pd.DataFrame:
    shown = [datasets.c[c] for c in ("id", "name", "rows", "columns", "bytes", "changes", "created_at")]
    query = select(*shown).where(datasets.c.user_id == user.id).order_by(datasets.c.id.desc())
    with engine.connect() as connection:
        rows = connection.execute(query).mappings().all()
    table = pd.DataFrame(rows, columns=[c.name for c in shown])
    table["changes"] = table["changes"].map(json.loads)
    return table


def load_dataset(engine: Engine, user: User, dataset_id: int) -> tuple[str, pd.DataFrame]:
    query = select(datasets.c.name, datasets.c.content).where(
        datasets.c.id == dataset_id, datasets.c.user_id == user.id
    )
    with engine.connect() as connection:
        row = connection.execute(query).first()
    if row is None:
        # The same message whether it never existed or belongs to somebody else.
        raise AccountError("That dataset does not exist.")
    add_audit(engine, user.username, "dataset opened", f"number {dataset_id}")
    return row.name, pd.read_parquet(BytesIO(row.content))


def delete_dataset(engine: Engine, user: User, dataset_id: int) -> None:
    with engine.begin() as connection:
        result = connection.execute(
            delete(datasets).where(datasets.c.id == dataset_id, datasets.c.user_id == user.id)
        )
    if result.rowcount == 0:
        raise AccountError("That dataset does not exist.")
    add_audit(engine, user.username, "dataset deleted", f"number {dataset_id}")
