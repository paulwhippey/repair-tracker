"""The Host page."""

from flask import Blueprint, current_app, render_template

from . import auth, hoststatus

blueprint = Blueprint("host", __name__)


@blueprint.before_request
def _require_login():
    """Send anyone not logged in to the login page."""
    return auth.require_login()


@blueprint.route("/host")
def show_host():
    """GET /host: show the host report."""
    report = hoststatus.collect(hoststatus.Sources.from_config(current_app.config))
    return render_template("host.html", report=report, problems=report.problems())
