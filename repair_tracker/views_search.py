"""The search page and the CSV downloads."""

from datetime import date

from flask import Blueprint, Response, redirect, render_template, request, url_for

from . import auth, export, search
from .db import get_db

blueprint = Blueprint("search", __name__)


@blueprint.before_request
def _require_login():
    """Send anyone not logged in to the login page."""
    return auth.require_login()


@blueprint.route("/search")
def search_page():
    """GET /search?q=...: show results, or open the record if q is an item or part code."""
    text = request.args.get("q", "").strip()
    db = get_db()
    # A scanned label arrives as its code.
    found = search.find_by_code(db, text) if text else None
    if isinstance(found, tuple):
        kind, record_id = found
        if kind == "item":
            return redirect(url_for("items.show_item", item_id=record_id))
        return redirect(url_for("stock.show_component", component_id=record_id))
    results = None if found == search.UNKNOWN_CODE or not text else search.search_all(db, text)
    return render_template(
        "search.html",
        unknown_code=found == search.UNKNOWN_CODE,
        q=text[: search.MAX_QUERY_LENGTH],
        results=results,
        highlight=search.highlight,
        limit=search.LIMIT,
    )


def _download(name: str, content: str) -> Response:
    """Wrap CSV text in a download named with the export name and today's date."""
    # The byte order mark lets Excel read the file as UTF-8 (keeps £ and accents).
    response = Response("\ufeff" + content, mimetype="text/csv")
    response.headers["Content-Disposition"] = (
        f'attachment; filename="repair-tracker-{name}-{date.today().isoformat()}.csv"'
    )
    return response


@blueprint.route("/export/items.csv")
def export_items():
    """GET /export/items.csv: download every item."""
    return _download("items", export.items_csv(get_db()))


@blueprint.route("/export/components.csv")
def export_components():
    """GET /export/components.csv: download every component."""
    return _download("components", export.components_csv(get_db()))


@blueprint.route("/export/stock-movements.csv")
def export_movements():
    """GET /export/stock-movements.csv: download every stock movement."""
    return _download("stock-movements", export.movements_csv(get_db()))
