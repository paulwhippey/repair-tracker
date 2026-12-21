"""Repair Tracker: a Flask app for repairs, the repair log and component stock."""

import os
import secrets
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from flask import Flask, request, url_for
from flask import g as request_state
from werkzeug.middleware.proxy_fix import ProxyFix

from . import (
    auth,
    branding,
    cli,
    csrf,
    db,
    hoststatus,
    items,
    money,
    settings,
    stages,
    status,
    stock,
    views_config,
    views_documents,
    views_host,
    views_items,
    views_labels,
    views_reports,
    views_search,
    views_stock,
)
from .db import get_db


def _env_seconds(name: str, default: int) -> int:
    """Read a number of seconds from an environment variable, or use `default` if unset.
    Raises RuntimeError unless it is a whole number from 0 to two years.
    """
    text = os.environ.get(name, "")
    if not text.strip():
        return default
    try:
        value = int(text)
    except ValueError:
        value = -1
    if not 0 <= value <= 2 * 365 * 24 * 3600:
        raise RuntimeError(f"{name} must be a whole number of seconds from 0 to 63072000.")
    return value


def _load_secret_key(instance_path: str) -> str:
    """Return the session signing key: from the environment, else a file made on first run.
    The key must stay secret and not change, or everyone is signed out.
    """
    from_env = os.environ.get("REPAIR_TRACKER_SECRET_KEY")
    if from_env:
        return from_env
    path = Path(instance_path) / "secret_key"
    if not path.exists():
        # O_EXCL stops two starting processes both writing a key. 0o600: owner only.
        file_descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(file_descriptor, "w") as handle:
            handle.write(secrets.token_hex(32))
    return path.read_text().strip()


def create_app(test_config: dict | None = None, instance_path: str | None = None) -> Flask:
    """Build the web app. test_config overrides the settings (for tests).
    instance_path is the folder for the database, uploads and secret key.
    """
    # Imported here because backup.py also runs as a program; a top import makes Python warn.
    from . import backup

    # On the host this points at /var/lib/repair-tracker, so the web server and tools agree.
    instance_path = instance_path or os.environ.get("REPAIR_TRACKER_INSTANCE") or None
    if instance_path:
        # Flask needs an absolute path, so make a relative one from the current folder.
        instance_path = os.path.abspath(instance_path)
    app = Flask(__name__, instance_path=instance_path, instance_relative_config=True)
    Path(app.instance_path).mkdir(parents=True, exist_ok=True)

    app.config.from_mapping(
        DATABASE=os.path.join(app.instance_path, "repair_tracker.db"),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        # REPAIR_TRACKER_HTTPS=1: Caddy serves HTTPS in front of the app. Turns on secure
        # cookies, trust of Caddy's scheme header, and HSTS. Only set it if the app listens
        # on 127.0.0.1.
        HTTPS=os.environ.get("REPAIR_TRACKER_HTTPS") == "1",
        SESSION_COOKIE_SECURE=os.environ.get("REPAIR_TRACKER_HTTPS") == "1",
        # How long browsers must keep using HTTPS. Short, so a certificate mistake clears soon.
        HSTS_SECONDS=_env_seconds("REPAIR_TRACKER_HSTS_SECONDS", 7 * 24 * 3600),
        PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
        UPLOAD_DIR=os.path.join(app.instance_path, "uploads"),
        MAX_CONTENT_LENGTH=60 * 1024 * 1024,  # a 50 MB PDF or five 10 MB photos, plus the form
        TIMEZONE="Europe/London",
        # The P21 prints 203 dots to the inch: 320 dots is 40 mm and 96 dots is 12 mm.
        LABEL_LENGTH_DOTS=320,
        LABEL_HEIGHT_DOTS=96,
        # The backup script writes its result here. A failure, or no backup for this many
        # days, shows a warning on every page.
        BACKUP_STATUS_FILE=os.path.join(app.instance_path, backup.STATUS_NAME),
        BACKUP_STALE_DAYS=30,
        # Host warning on every page (disk, memory, heat, restart). Set HOST_BANNER=0 to hide.
        HOST_BANNER=os.environ.get("REPAIR_TRACKER_HOST_BANNER", "1") != "0",
        HOST_DISK_WARN_PERCENT=85,
        HOST_DISK_ERROR_PERCENT=95,
    )
    if test_config:
        app.config.update(test_config)
    if app.config["HTTPS"]:
        app.config["SESSION_COOKIE_SECURE"] = True
        # Trust Caddy's scheme header, one proxy deep. Safe as only Caddy can reach the app.
        app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1)
    if not app.config.get("SECRET_KEY"):
        app.config["SECRET_KEY"] = _load_secret_key(app.instance_path)

    db.migrate(app.config["DATABASE"])
    app.teardown_appcontext(db.close_db)
    csrf.init_app(app)
    cli.init_app(app)
    app.register_blueprint(auth.blueprint)
    app.register_blueprint(views_reports.blueprint)
    app.register_blueprint(views_host.blueprint)
    app.register_blueprint(views_config.blueprint)
    app.register_blueprint(views_config.public)
    app.register_blueprint(views_items.blueprint)
    app.register_blueprint(views_stock.blueprint)
    app.register_blueprint(views_documents.blueprint)
    app.register_blueprint(views_search.blueprint)
    app.register_blueprint(views_labels.blueprint)

    zone = ZoneInfo(app.config["TIMEZONE"])

    def local_time(stamp: str) -> str:
        # Template filter: show a stored UTC time in local time, e.g. "11 Dec 2026, 12:07".
        moment = datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone(zone)
        return moment.strftime("%d %b %Y, %H:%M")

    @app.context_processor
    def backup_warning():
        # Give every page the backup warning, or None.
        return {
            "backup_warning": backup.banner_message(
                app.config["BACKUP_STATUS_FILE"], app.config["BACKUP_STALE_DAYS"]
            )
        }

    @app.context_processor
    def host_warning():
        # Give every page the host warning, or None. Runs on every page, so the check is quick.
        if not app.config["HOST_BANNER"] or request_state.get("user") is None:
            return {"host_warning": None}
        report = hoststatus.collect(hoststatus.Sources.from_config(app.config), quick=True)
        return {"host_warning": hoststatus.banner_text(report)}

    @app.context_processor
    def current_user():
        # Give every page `current_user`, or None if nobody is signed in.
        return {"current_user": request_state.get("user")}

    def branding_logo():
        # Template helper: the sign-in logo as {url, width, height}, or None. The URL has a
        # hash so browsers refetch only a changed logo.
        row = branding.get_logo(get_db())
        if row is None:
            return None
        return {
            "url": url_for("branding.logo", v=row["sha256"][:12]),
            "width": row["width"],
            "height": row["height"],
        }

    app.jinja_env.globals["branding_logo"] = branding_logo
    app.jinja_env.globals["current_theme"] = lambda: settings.theme(get_db())

    def favicon_links():
        # Template helper: the URLs of the favicon's two pictures, or None. Hashed like the logo.
        digest = branding.favicon_hash(get_db())
        if digest is None:
            return None
        return {
            "ico": url_for("branding.favicon_ico", v=digest[:12]),
            "png": url_for("branding.favicon_png", v=digest[:12]),
        }

    app.jinja_env.globals["favicon_links"] = favicon_links
    app.jinja_env.filters["pounds"] = money.format_pence
    app.jinja_env.filters["days_text"] = stages.days_text
    app.jinja_env.filters["short_date"] = stages.short_date
    app.jinja_env.filters["local_time"] = local_time
    app.jinja_env.filters["status_label"] = status.LABELS.get
    app.jinja_env.globals["item_code"] = items.item_code
    app.jinja_env.globals["component_code"] = stock.component_code

    @app.after_request
    def set_security_headers(response):
        # Add the browser security headers to every response.
        # setdefault lets a route set its own policy, as the photo route does.
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; object-src 'none'; "
            "base-uri 'self'; form-action 'self'; frame-ancestors 'none'",
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "same-origin"
        if app.config["HTTPS"] and request.is_secure and app.config["HSTS_SECONDS"] > 0:
            response.headers.setdefault(
                "Strict-Transport-Security", f"max-age={app.config['HSTS_SECONDS']}"
            )
        response.headers.setdefault("Cache-Control", "no-store")
        return response

    return app
