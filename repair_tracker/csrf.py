"""Blocks forged cross-site requests (CSRF). Every POST must carry the session's token."""

import hmac
import secrets

from flask import Flask, abort, request, session

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def get_token() -> str:
    """Return this session's CSRF token, making it on first use."""
    if "_csrf" not in session:
        session["_csrf"] = secrets.token_urlsafe(32)
    return session["_csrf"]


def check_token() -> None:
    """Abort with 400 if a data-changing request lacks the session's CSRF token.
    The token is read from the form field or the X-CSRF-Token header.
    """
    if request.method in SAFE_METHODS:
        return
    expected = session.get("_csrf", "")
    supplied = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token", "")
    # compare_digest takes the same time however much matches.
    if not expected or not hmac.compare_digest(expected, supplied):
        abort(400, "Missing or invalid CSRF token.")


def init_app(app: Flask) -> None:
    """Check every request and add `csrf_token()` to templates."""
    app.jinja_env.globals["csrf_token"] = get_token
    app.before_request(check_token)
