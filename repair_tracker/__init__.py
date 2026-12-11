"""Repair Tracker: track repairs, a repair log and component stock."""

import os
import secrets
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from flask import Flask

from . import (
    auth,
    cli,
    csrf,
    db,
    items,
    main,
    money,
    status,
    stock,
    views_documents,
    views_items,
    views_stock,
)


def _load_secret_key(instance_path: str) -> str:
    """Use the key from the environment, or make one on first run and keep it in a file.

    The key signs the session cookie. It must stay secret and stay the same between restarts,
    otherwise everyone is logged out. The file is readable by its owner only.
    """
    from_env = os.environ.get("REPAIR_TRACKER_SECRET_KEY")
    if from_env:
        return from_env
    path = Path(instance_path) / "secret_key"
    if not path.exists():
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as handle:
            handle.write(secrets.token_hex(32))
    return path.read_text().strip()


def create_app(test_config: dict | None = None, instance_path: str | None = None) -> Flask:
    app = Flask(__name__, instance_path=instance_path, instance_relative_config=True)
    Path(app.instance_path).mkdir(parents=True, exist_ok=True)

    app.config.from_mapping(
        DATABASE=os.path.join(app.instance_path, "repair_tracker.db"),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        # Turn this on once the app is served over HTTPS (phase 9).
        SESSION_COOKIE_SECURE=os.environ.get("REPAIR_TRACKER_HTTPS") == "1",
        PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
        UPLOAD_DIR=os.path.join(app.instance_path, "uploads"),
        MAX_CONTENT_LENGTH=60 * 1024 * 1024,  # a 50 MB PDF or five 10 MB photos, plus the form
        TIMEZONE="Europe/London",
    )
    if test_config:
        app.config.update(test_config)
    # Flask sets SECRET_KEY to None by default, so check for a real value.
    if not app.config.get("SECRET_KEY"):
        app.config["SECRET_KEY"] = _load_secret_key(app.instance_path)

    db.migrate(app.config["DATABASE"])
    app.teardown_appcontext(db.close_db)
    csrf.init_app(app)
    cli.init_app(app)
    app.register_blueprint(auth.bp)
    app.register_blueprint(main.bp)
    app.register_blueprint(views_items.bp)
    app.register_blueprint(views_stock.bp)
    app.register_blueprint(views_documents.bp)

    zone = ZoneInfo(app.config["TIMEZONE"])

    def local_time(stamp: str) -> str:
        """Show a stored UTC time in the local time zone, such as '11 Dec 2026, 12:07'."""
        moment = datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone(zone)
        return moment.strftime("%d %b %Y, %H:%M")

    app.jinja_env.filters["pounds"] = money.format_pence
    app.jinja_env.filters["local_time"] = local_time
    app.jinja_env.filters["status_label"] = status.LABELS.get
    app.jinja_env.globals["item_code"] = items.item_code
    app.jinja_env.globals["component_code"] = stock.component_code

    @app.after_request
    def set_security_headers(response):
        # A page may set a stricter policy itself, as the photo route does.
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; object-src 'none'; "
            "base-uri 'self'; form-action 'self'; frame-ancestors 'none'",
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["Cache-Control"] = "no-store"
        return response

    return app
