"""The search page and the CSV downloads."""

from datetime import date

from flask import Blueprint, Response, redirect, render_template, request, url_for

from . import auth, export, search
from .db import get_db

bp = Blueprint("search", __name__)


@bp.before_request
def _require_login():
    return auth.require_login()


@bp.route("/search")
def search_page():
    text = request.args.get("q", "").strip()
    db = get_db()
    # A scanned label arrives here as its code. Open the record, and say so if there is none.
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


@bp.route("/scan")
def scan():
    """A page for scanning labels: one big box that has the cursor, and nothing else to type in.

    A scan opens the item or part. A code that matches nothing, or text that is not a code at
    all, says so here, with the box ready for the next scan.
    """
    text = request.args.get("code", "").strip()
    problem = None
    if text:
        found = search.find_by_code(get_db(), text)
        if isinstance(found, tuple):
            kind, record_id = found
            if kind == "item":
                return redirect(url_for("items.show_item", item_id=record_id))
            return redirect(url_for("stock.show_component", component_id=record_id))
        shown = text[: search.MAX_QUERY_LENGTH]
        problem = (
            f"No item or part has the code {shown}. Check the label."
            if found == search.UNKNOWN_CODE
            else f"{shown} is not a label code. Scan the barcode on an item or a part."
        )
    return render_template("scan.html", problem=problem)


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
