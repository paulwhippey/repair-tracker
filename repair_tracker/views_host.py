"""The Host page: how the host is doing, and the same figures as the warning banner."""

from flask import Blueprint, current_app, render_template

from . import auth, hoststatus

bp = Blueprint("host", __name__)


@bp.before_request
def _require_login():
    return auth.require_login()


@bp.route("/host")
def show_host():
    report = hoststatus.collect(hoststatus.Sources.from_config(current_app.config))
    return render_template("host.html", report=report, problems=report.problems())
