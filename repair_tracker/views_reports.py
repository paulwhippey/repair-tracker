"""The Reports page and its CSV downloads."""

from datetime import date, datetime
from zoneinfo import ZoneInfo

from flask import Blueprint, Response, abort, current_app, render_template, request

from . import auth, charts, export, reports
from .charts import Series
from .db import get_db

blueprint = Blueprint("reports", __name__)


@blueprint.before_request
def _require_login():
    """Require a signed-in user for every page here."""
    return auth.require_login()


def _zone() -> ZoneInfo:
    """Return the configured local time zone."""
    return ZoneInfo(current_app.config["TIMEZONE"])


def _year() -> int:
    """Return the ?year= value, or this year. Aborts with 400 if it is bad."""
    this_year = datetime.now(_zone()).year
    try:
        return reports.parse_year(request.args.get("year"), this_year)
    except ValueError:
        abort(400)


@blueprint.route("/reports")
def index():
    """GET /reports: show the figures, four charts and downloads for a year."""
    db = get_db()
    year = _year()
    this_year = datetime.now(_zone()).year
    data = reports.build(db, year, _zone())
    months = data["months"]
    labels = [month["label"] for month in months]

    # One figure for each month, in order.
    def column(name: str) -> list[int]:
        return [month[name] for month in months]

    money_chart = charts.bar_chart(
        "chart-money",
        f"Money in and money out, {year}",
        "Sales, and what was spent on items, fees and parts, for each month.",
        labels,
        [
            Series("Money in", "bar-in", column("sales")),
            Series("Money out", "bar-out", column("money_out")),
        ],
    )
    profit_chart = charts.bar_chart(
        "chart-profit",
        f"Profit, {year}",
        "Profit on items sold in each month, less the loss on items scrapped.",
        labels,
        [Series("Profit", "bar-gain", column("profit"))],
        signed=True,
    )
    parts_chart = charts.bar_chart(
        "chart-parts",
        f"Parts bought and used, {year}",
        "The cost of parts received into stock, and of parts used on repairs, each month.",
        labels,
        [
            Series("Parts bought", "bar-bought", column("parts_bought")),
            Series("Parts used", "bar-used", column("parts_used")),
        ],
    )
    repairs_chart = charts.bar_chart(
        "chart-repairs",
        f"Items acquired, repaired and sold, {year}",
        "How many items were acquired, repaired and sold in each month.",
        labels,
        [
            Series("Acquired", "bar-acquired", column("acquired")),
            Series("Repaired", "bar-repaired", column("repaired")),
            Series("Sold", "bar-sold", column("sold")),
        ],
        money=False,
    )
    return render_template(
        "reports.html",
        data=data,
        year=year,
        years=reports.available_years(db, this_year),
        downloads=sorted(export.REPORT_DOWNLOADS),
        overview=reports.overview(db),
        money_chart=money_chart,
        profit_chart=profit_chart,
        parts_chart=parts_chart,
        repairs_chart=repairs_chart,
    )


@blueprint.route("/reports/<name>.csv")
def download(name: str):
    """GET /reports/<name>.csv: send one report as a CSV file for the year."""
    builder = export.REPORT_DOWNLOADS.get(name)
    if builder is None:
        abort(404)
    year = _year()
    data = reports.build(get_db(), year, _zone())
    # The byte order mark makes Excel read the file as UTF-8.
    response = Response("\ufeff" + builder(data), mimetype="text/csv")
    response.headers["Content-Disposition"] = (
        f'attachment; filename="repair-tracker-report-{name}-{year}-{date.today().isoformat()}.csv"'
    )
    return response
