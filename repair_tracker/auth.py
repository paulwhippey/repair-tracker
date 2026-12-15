"""Login, logout and the rules that protect them."""

import functools
from urllib.parse import urlparse

from flask import (
    Blueprint,
    flash,
    g,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

from . import activity
from .db import get_db

bp = Blueprint("auth", __name__)

MAX_FAILURES = 5
LOCKOUT_MINUTES = 15
# A real hash to check against when the username does not exist. Without it, an unknown user
# would be answered faster than a known one, which would reveal which usernames exist.
_DUMMY_HASH = generate_password_hash("not-a-real-password")


@bp.before_app_request
def load_logged_in_user():
    user_id = session.get("user_id")
    g.user = None
    if user_id is not None:
        g.user = (
            get_db().execute("SELECT id, username FROM users WHERE id = ?", (user_id,)).fetchone()
        )
        if g.user is None:
            session.clear()


def require_login():
    """Send a visitor who is not signed in to the login page. Returns None if they are."""
    if g.user is None:
        return redirect(url_for("auth.login", next=request.path))
    return None


def login_required(view):
    @functools.wraps(view)
    def wrapped(**kwargs):
        return require_login() or view(**kwargs)

    return wrapped


def _is_locked(db, username: str) -> bool:
    row = db.execute(
        "SELECT COUNT(*) AS n FROM login_failures WHERE username = ?"
        " AND attempted_at > strftime('%Y-%m-%dT%H:%M:%SZ', 'now', ?)",
        (username, f"-{LOCKOUT_MINUTES} minutes"),
    ).fetchone()
    return row["n"] >= MAX_FAILURES


def _record_failure(db, username: str) -> None:
    db.execute("INSERT INTO login_failures (username) VALUES (?)", (username,))
    # Keep the table small by removing failures more than a day old.
    db.execute(
        "DELETE FROM login_failures"
        " WHERE attempted_at < strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-1 day')"
    )


def _safe_next(target: str | None) -> str:
    """Where to go after signing in.

    That is the page the person was trying to reach, if it is a page on this site, and
    otherwise the Items list. A redirect to another site is never followed. The home page
    ("/") counts as "no particular page", because being sent to sign in from the bare address
    should still end at the Items list.
    """
    landing = url_for("items.list_items")
    if not target:
        return landing
    parts = urlparse(target)
    if parts.scheme or parts.netloc or not target.startswith("/") or target.startswith("//"):
        return landing
    if parts.path == "/":
        return landing
    return target


@bp.route("/login", methods=("GET", "POST"))
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        # Failures are tracked by lower-case name, trimmed so junk input cannot bloat the table.
        key = username.lower()[:64]
        db = get_db()

        if _is_locked(db, key):
            flash("Too many failed attempts. Try again in 15 minutes.", "error")
            return render_template("login.html"), 429

        user = db.execute(
            "SELECT id, username, password_hash FROM users WHERE username = ?", (username,)
        ).fetchone()
        password_ok = check_password_hash(user["password_hash"] if user else _DUMMY_HASH, password)

        if user is None or not password_ok:
            _record_failure(db, key)
            db.commit()
            flash("Incorrect username or password.", "error")
            return render_template("login.html"), 200

        db.execute("DELETE FROM login_failures WHERE username = ?", (key,))
        # Start a fresh session on login so nothing from before it carries over.
        session.clear()
        session["user_id"] = user["id"]
        session.permanent = True
        activity.record(db, user["id"], "login")
        db.commit()
        return redirect(_safe_next(request.args.get("next")))

    return render_template("login.html")


@bp.route("/logout", methods=("POST",))
def logout():
    if g.user is not None:
        db = get_db()
        activity.record(db, g.user["id"], "logout")
        db.commit()
    session.clear()
    return redirect(url_for("auth.login"))
