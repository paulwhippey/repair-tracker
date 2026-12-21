"""Login, logout and the rules that protect them."""

import functools
from urllib.parse import urlparse

from flask import (
    Blueprint,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask import (
    g as request_state,
)
from werkzeug.security import check_password_hash, generate_password_hash

from . import activity
from .db import get_db

blueprint = Blueprint("auth", __name__)

# Failed sign-ins allowed within LOCKOUT_MINUTES before the name is locked.
MAX_FAILURES = 5
LOCKOUT_MINUTES = 15
# Checked when the username is unknown, so the reply takes as long as for a known user.
_DUMMY_HASH = generate_password_hash("not-a-real-password")


@blueprint.before_app_request
def load_logged_in_user():
    """Set g.user from the session before each request. Clear a session for a deleted user."""
    user_id = session.get("user_id")
    request_state.user = None
    if user_id is not None:
        request_state.user = (
            get_db().execute("SELECT id, username FROM users WHERE id = ?", (user_id,)).fetchone()
        )
        if request_state.user is None:
            session.clear()


def require_login():
    """Redirect a visitor who is not signed in to the login page, otherwise return None."""
    if request_state.user is None:
        return redirect(url_for("auth.login", next=request.path))
    return None


def login_required(view):
    """Wrap a view so only signed-in people can use it."""

    @functools.wraps(view)
    def wrapped(**kwargs):
        return require_login() or view(**kwargs)

    return wrapped


def _is_locked(db, username: str) -> bool:
    """Say whether this name has had MAX_FAILURES failed sign-ins in the last LOCKOUT_MINUTES."""
    row = db.execute(
        "SELECT COUNT(*) AS n FROM login_failures WHERE username = ?"
        " AND attempted_at > strftime('%Y-%m-%dT%H:%M:%SZ', 'now', ?)",
        (username, f"-{LOCKOUT_MINUTES} minutes"),
    ).fetchone()
    return row["n"] >= MAX_FAILURES


def _record_failure(db, username: str) -> None:
    """Record one failed sign-in for this name. The caller commits."""
    db.execute("INSERT INTO login_failures (username) VALUES (?)", (username,))
    # Drop failures more than a day old.
    db.execute(
        "DELETE FROM login_failures"
        " WHERE attempted_at < strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-1 day')"
    )


def _safe_next(target: str | None) -> str:
    """Return where to go after sign-in: the wanted page if it is on this site, else the Items list.
    Other sites and the home page ("/") go to the Items list.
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


@blueprint.route("/login", methods=("GET", "POST"))
def login():
    """GET /login: show the form. POST /login: sign in, or reply 429 if the name is locked."""
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        # Lower-case and cut short so odd input cannot bloat the table.
        key = username.lower()[:64]
        db = get_db()

        if _is_locked(db, key):
            flash("Too many failed attempts. Try again in 15 minutes.", "error")
            return render_template("login.html"), 429

        user = db.execute(
            "SELECT id, username, password_hash FROM users WHERE username = ?", (username,)
        ).fetchone()
        # Check a hash even for an unknown user, so timing does not reveal usernames.
        password_ok = check_password_hash(user["password_hash"] if user else _DUMMY_HASH, password)

        if user is None or not password_ok:
            _record_failure(db, key)
            db.commit()
            flash("Incorrect username or password.", "error")
            return render_template("login.html"), 200

        db.execute("DELETE FROM login_failures WHERE username = ?", (key,))
        # Fresh session, so nothing from before sign-in carries over.
        session.clear()
        session["user_id"] = user["id"]
        session.permanent = True
        activity.record(db, user["id"], "login")
        db.commit()
        return redirect(_safe_next(request.args.get("next")))

    return render_template("login.html")


@blueprint.route("/logout", methods=("POST",))
def logout():
    """POST /logout: end the session and go to the login page. POST only, so a link cannot do it."""
    if request_state.user is not None:
        db = get_db()
        activity.record(db, request_state.user["id"], "logout")
        db.commit()
    session.clear()
    return redirect(url_for("auth.login"))
