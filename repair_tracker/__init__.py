"""Repair Tracker: track repairs, a repair log and component stock."""

import os
import secrets
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from flask import Flask, g, request, url_for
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
    # Imported here, not at the top, because backup.py is also run as a program on its own
    # (python3 -m repair_tracker.backup). If the package imported it first, Python would warn.
    from . import backup

    # On the host, REPAIR_TRACKER_INSTANCE points at /var/lib/repair-tracker, so that the web
    # server and the command line tools both find the data without being told.
    instance_path = instance_path or os.environ.get("REPAIR_TRACKER_INSTANCE") or None
    if instance_path:
        # Flask insists on an absolute path, so a relative one such as instance-demo, typed
        # when trying the app out on a Mac, is taken from the folder the command was run in.
        instance_path = os.path.abspath(instance_path)
    app = Flask(__name__, instance_path=instance_path, instance_relative_config=True)
    Path(app.instance_path).mkdir(parents=True, exist_ok=True)

    app.config.from_mapping(
        DATABASE=os.path.join(app.instance_path, "repair_tracker.db"),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        # REPAIR_TRACKER_HTTPS=1 says the app is served over HTTPS by Caddy, which sits in front
        # of it on this host. The session cookie is then only sent securely, the app believes
        # Caddy about whether a request was secure, and it sends the HSTS header. Only set it
        # when the app listens on 127.0.0.1, so that nothing but Caddy can reach it.
        HTTPS=os.environ.get("REPAIR_TRACKER_HTTPS") == "1",
        SESSION_COOKIE_SECURE=os.environ.get("REPAIR_TRACKER_HTTPS") == "1",
        # How long a browser must keep using HTTPS for this host after seeing the header. It is
        # short to begin with, so a mistake with the certificate is not locked in for long.
        HSTS_SECONDS=_env_seconds("REPAIR_TRACKER_HSTS_SECONDS", 7 * 24 * 3600),
        PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
        UPLOAD_DIR=os.path.join(app.instance_path, "uploads"),
        MAX_CONTENT_LENGTH=60 * 1024 * 1024,  # a 50 MB PDF or five 10 MB photos, plus the form
        TIMEZONE="Europe/London",
        # The P21 prints 203 dots to the inch: 320 dots is 40 mm and 96 dots is 12 mm.
        LABEL_LENGTH_DOTS=320,
        LABEL_HEIGHT_DOTS=96,
        # The backup script writes how the last backup went to this file. A failed backup, or
        # none for this many days, shows a warning on every page.
        BACKUP_STATUS_FILE=os.path.join(app.instance_path, backup.STATUS_NAME),
        BACKUP_STALE_DAYS=30,
        # The warning at the top of every page when the host is short of disk or memory, too
        # hot, or needs a restart. REPAIR_TRACKER_HOST_BANNER=0 turns it off.
        HOST_BANNER=os.environ.get("REPAIR_TRACKER_HOST_BANNER", "1") != "0",
        HOST_DISK_WARN_PERCENT=85,
        HOST_DISK_ERROR_PERCENT=95,
    )
    if test_config:
        app.config.update(test_config)
    if app.config["HTTPS"]:
        app.config["SESSION_COOKIE_SECURE"] = True
        # Caddy tells the app, with this header, whether the visitor used HTTPS. Only the
        # scheme is believed, and only one proxy deep. This is safe because the app listens on
        # this host's own address, so a visitor cannot send the header to it directly.
        app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1)
    # Flask sets SECRET_KEY to None by default, so check for a real value.
    if not app.config.get("SECRET_KEY"):
        app.config["SECRET_KEY"] = _load_secret_key(app.instance_path)

    db.migrate(app.config["DATABASE"])
    app.teardown_appcontext(db.close_db)
    csrf.init_app(app)
    cli.init_app(app)
    app.register_blueprint(auth.bp)
    app.register_blueprint(views_reports.bp)
    app.register_blueprint(views_host.bp)
    app.register_blueprint(views_config.bp)
    app.register_blueprint(views_config.public)
    app.register_blueprint(views_items.bp)
    app.register_blueprint(views_stock.bp)
    app.register_blueprint(views_documents.bp)
    app.register_blueprint(views_search.bp)
    app.register_blueprint(views_labels.bp)

    zone = ZoneInfo(app.config["TIMEZONE"])

    def local_time(stamp: str) -> str:
        """Show a stored UTC time in the local time zone, such as '11 Dec 2026, 12:07'."""
        moment = datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone(zone)
        return moment.strftime("%d %b %Y, %H:%M")

    @app.context_processor
    def backup_warning():
        return {
            "backup_warning": backup.banner_message(
                app.config["BACKUP_STATUS_FILE"], app.config["BACKUP_STALE_DAYS"]
            )
        }

    @app.context_processor
    def host_warning():
        # Worked out for every page a signed-in person opens, so it only reads a few small
        # files and asks the disk its size. The photo and backup folders are not walked.
        if not app.config["HOST_BANNER"] or g.get("user") is None:
            return {"host_warning": None}
        report = hoststatus.collect(hoststatus.Sources.from_config(app.config), quick=True)
        return {"host_warning": hoststatus.banner_text(report)}

    def branding_logo():
        """The sign-in logo as {url, width, height}, or None. The address carries the picture's
        hash, so a new logo is fetched at once and an unchanged one is not fetched again."""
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
        """The addresses of the favicon's two pictures, or None. Each carries the hash, so a
        new favicon is fetched at once."""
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
        # A page may set a stricter policy itself, as the photo route does.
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
        # A route may choose a gentler policy, as the photo thumbnails do.
        response.headers.setdefault("Cache-Control", "no-store")
        return response

    return app
