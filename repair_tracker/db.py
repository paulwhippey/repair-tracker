"""Database access and migrations.

Each request gets one SQLite connection, stored on Flask's ``g`` object and closed when the
request ends. Schema changes are numbered SQL files in ``migrations/``, applied in order and
recorded in the ``schema_migrations`` table so each runs only once.
"""

import fcntl
import re
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from flask import current_app, g

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
_MIGRATION_NAME = re.compile(r"^(\d{4})_[a-z0-9_]+\.sql$")


def connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    # SQLite does not enforce foreign keys unless asked to, once per connection.
    conn.execute("PRAGMA foreign_keys = ON")
    # Wait up to 5 seconds for a lock instead of failing at once.
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def get_db() -> sqlite3.Connection:
    if "db" not in g:
        g.db = connect(current_app.config["DATABASE"])
    return g.db


def close_db(_exc: BaseException | None = None) -> None:
    db = g.pop("db", None)
    if db is not None:
        db.close()


@contextmanager
def write_transaction(db: sqlite3.Connection) -> Iterator[None]:
    """Run a read-then-write change safely.

    BEGIN IMMEDIATE takes the write lock straight away, so nobody else can change the data
    between this code reading a value and writing the result. Everything inside either all
    happens or, if there is an error, none of it does.
    """
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        db.rollback()
        raise
    db.commit()


def require_fts5() -> None:
    """Stop with a clear message if this Python's SQLite cannot do full-text search."""
    probe = sqlite3.connect(":memory:")
    try:
        probe.execute("CREATE VIRTUAL TABLE probe USING fts5(x)")
    except sqlite3.OperationalError:
        raise RuntimeError(
            "This Python's SQLite was built without FTS5, which search needs. "
            "Ubuntu's own python3 includes it."
        ) from None
    finally:
        probe.close()


@contextmanager
def _migration_lock(path: str) -> Iterator[None]:
    """Let one process at a time run migrations.

    The web server starts several worker processes, and each one starts the app. Without this
    they would all try to create the same tables at once, and all but one would crash.
    """
    with open(path + ".migrate.lock", "a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def migrate(path: str, target: str | None = None) -> list[str]:
    """Apply any migrations that have not run yet. Returns the versions applied.

    If target is given, stop after that version. This is for tests of a single upgrade.
    """
    require_fts5()
    with _migration_lock(path):
        return _apply_migrations(path, target)


def _apply_migrations(path: str, target: str | None) -> list[str]:
    conn = connect(path)
    applied_now: list[str] = []
    try:
        # WAL mode survives sudden power loss better and lets readers work during a write.
        # The setting is stored in the database file, so it only needs setting once.
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            " version TEXT PRIMARY KEY,"
            " applied_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')))"
        )
        done = {row["version"] for row in conn.execute("SELECT version FROM schema_migrations")}
        for file in sorted(MIGRATIONS_DIR.glob("*.sql")):
            match = _MIGRATION_NAME.match(file.name)
            if match is None:
                raise ValueError(f"Bad migration file name: {file.name}")
            version = match.group(1)
            if target is not None and version > target:
                break
            if version in done:
                continue
            # Each migration file records its own version as its last statement, so the
            # change and the record of it succeed or fail together.
            script = "BEGIN IMMEDIATE;\n" + file.read_text() + "\nCOMMIT;"
            try:
                conn.executescript(script)
            except sqlite3.Error:
                conn.rollback()
                raise
            recorded = conn.execute(
                "SELECT 1 FROM schema_migrations WHERE version = ?", (version,)
            ).fetchone()
            if recorded is None:
                raise RuntimeError(f"Migration {file.name} did not record its version.")
            applied_now.append(version)
    finally:
        conn.close()
    return applied_now
