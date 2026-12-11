"""The search page and the CSV downloads."""

from datetime import date

from flask import Blueprint, Response, render_template, request

from . import auth, export, search
from .db import get_db

bp = Blueprint("search", __name__)


@bp.before_request
def _require_login():
    return auth.require_login()


@bp.route("/search")
def search_page():
    text = request.args.get("q", "").strip()
    results = search.search_all(get_db(), text) if text else None
    return render_template(
        "search.html",
        q=text[: search.MAX_QUERY_LENGTH],
        results=results,
        highlight=search.highlight,
        limit=search.LIMIT,
    )


def _download(name: str, content: str) -> Response:
    # The byte order mark at the start lets Excel recognise the file as UTF-8, so a £ sign
    # or an accented letter is not garbled.
    response = Response("\ufeff" + content, mimetype="text/csv")
    response.headers["Content-Disposition"] = (
        f'attachment; filename="repair-tracker-{name}-{date.today().isoformat()}.csv"'
    )
    return response


@bp.route("/export/items.csv")
def export_items():
    return _download("items", export.items_csv(get_db()))


@bp.route("/export/components.csv")
def export_components():
    return _download("components", export.components_csv(get_db()))


@bp.route("/export/stock-movements.csv")
def export_movements():
    return _download("stock-movements", export.movements_csv(get_db()))
