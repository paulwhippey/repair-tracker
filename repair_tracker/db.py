"""Opens the SQLite database and applies the numbered SQL files in migrations/, once each."""

import fcntl
import re
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from flask import current_app
from flask import g as request_state

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
_MIGRATION_NAME = re.compile(r"^(\d{4})_[a-z0-9_]+\.sql$")


def connect(path: str) -> sqlite3.Connection:
    """Open the database file with foreign keys on and a 5 second lock wait."""
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    # SQLite ignores foreign keys unless this is set on each connection.
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def get_db() -> sqlite3.Connection:
    """Return this request's connection, opening it on first use."""
    if "db" not in request_state:
        request_state.db = connect(current_app.config["DATABASE"])
    return request_state.db


def close_db(_exc: BaseException | None = None) -> None:
    """Close this request's connection, if one was opened."""
    db = request_state.pop("db", None)
    if db is not None:
        db.close()


@contextmanager
def write_transaction(db: sqlite3.Connection) -> Iterator[None]:
    """Run the block as one transaction that holds the write lock from the start.
    Any error rolls everything back.
    """
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        db.rollback()
        raise
    db.commit()


def require_fts5() -> None:
    """Raise RuntimeError if this Python's SQLite has no FTS5 (full-text search)."""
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
    """Hold a file lock so only one worker process runs migrations at a time."""
    with open(path + ".migrate.lock", "a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def migrate(path: str, target: str | None = None) -> list[str]:
    """Apply migrations not yet run and return their versions.
    If target is given, stop after that version (used by tests).
    """
    require_fts5()
    with _migration_lock(path):
        return _apply_migrations(path, target)


def _apply_migrations(path: str, target: str | None) -> list[str]:
    """Run unrecorded migration files in order and return their versions.
    The caller must hold the migration lock. Raises ValueError for a badly named file.
    """
    conn = connect(path)
    applied_now: list[str] = []
    try:
        # WAL lets readers work during a write. It is stored in the file, so set once.
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            " version TEXT PRIMARY KEY,"
            " applied_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')))"
        )
        done = {row["version"] for row in conn.execute("SELECT version FROM schema_migrations")}
        # The four digit prefix sets the run order.
        for migration_file in sorted(MIGRATIONS_DIR.glob("*.sql")):
            match = _MIGRATION_NAME.match(migration_file.name)
            if match is None:
                raise ValueError(f"Bad migration file name: {migration_file.name}")
            version = match.group(1)
            if target is not None and version > target:
                break
            if version in done:
                continue
            # Each file records its own version, so change and record succeed together.
            script = "BEGIN IMMEDIATE;\n" + migration_file.read_text() + "\nCOMMIT;"
            # executescript commits first, so the script carries its own BEGIN.
            try:
                conn.executescript(script)
            except sqlite3.Error:
                conn.rollback()
                raise
            recorded = conn.execute(
                "SELECT 1 FROM schema_migrations WHERE version = ?", (version,)
            ).fetchone()
            if recorded is None:
                raise RuntimeError(f"Migration {migration_file.name} did not record its version.")
            applied_now.append(version)
    finally:
        conn.close()
    return applied_now
