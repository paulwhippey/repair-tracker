"""Protection against cross-site request forgery (CSRF).

Every form includes a secret token tied to the user's session. A forged request from another
site cannot know the token, so any POST without the right token is rejected.
"""

import hmac
import secrets

from flask import Flask, abort, request, session

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def get_token() -> str:
    if "_csrf" not in session:
        session["_csrf"] = secrets.token_urlsafe(32)
    return session["_csrf"]


def check_token() -> None:
    if request.method in SAFE_METHODS:
        return
    expected = session.get("_csrf", "")
    supplied = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token", "")
    # compare_digest takes the same time however many characters match.
    if not expected or not hmac.compare_digest(expected, supplied):
        abort(400, "Missing or invalid CSRF token.")


def init_app(app: Flask) -> None:
    app.jinja_env.globals["csrf_token"] = get_token
    app.before_request(check_token)
