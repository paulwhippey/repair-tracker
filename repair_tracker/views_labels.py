"""Label images, and the web address a scanned QR code opens."""

import re

from flask import Blueprint, Response, abort, current_app, redirect, request, url_for

from . import auth, items, labels, stock
from .db import get_db

bp = Blueprint("labels", __name__)

_CODE = re.compile(r"^([RC])-(\d{1,9})$", re.IGNORECASE)
_ITEM_REF = re.compile(r"^\d{12}$")


@bp.before_request
def _require_login():
    return auth.require_login()


def base_url() -> str:
    """The address phones use to reach the app, which goes into every QR code.

    It is the BASE_URL setting if there is one. Otherwise it is whatever address the browser is
    using now, which is wrong if the app is reached through an SSH tunnel as localhost.
    """
    return current_app.config["LABEL_BASE_URL"] or request.host_url.rstrip("/")


def panel(kind: str, record_id: int, code: str) -> dict:
    """What an item or component page needs to show its label."""
    url = f"{base_url()}/go/{code}"
    error = None
    try:
        labels.module_size(url, current_app.config["LABEL_HEIGHT_DOTS"])
    except labels.LabelError as problem:
        error = str(problem)
    endpoint, argument = (
        ("labels.item_label", "item_id")
        if kind == "item"
        else ("labels.component_label", "component_id")
    )
    return {"url": url, "error": error, "png": url_for(endpoint, **{argument: record_id})}


@bp.route("/go/<code>")
def go(code: str):
    """Where a scanned QR code lands: the item or component it stands for."""
    db = get_db()
    match = _CODE.match(code)
    if match:
        number = int(match.group(2))
        if match.group(1).upper() == "R" and items.get_item(db, number):
            return redirect(url_for("items.show_item", item_id=number))
        if match.group(1).upper() == "C" and stock.get_component(db, number):
            return redirect(url_for("stock.show_component", component_id=number))
    elif _ITEM_REF.match(code):
        row = db.execute("SELECT id FROM items WHERE item_ref = ?", (code,)).fetchone()
        if row:
            return redirect(url_for("items.show_item", item_id=row["id"]))
    abort(404)


def _rotation() -> str | None:
    rotate = request.args.get("rotate", "")
    if rotate not in ("", "cw", "ccw"):
        abort(400, "rotate must be cw or ccw.")
    return rotate or None


def _png(image, filename: str) -> Response:
    response = Response(labels.to_png(image), mimetype="image/png")
    if request.args.get("download") == "1":
        response.headers["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


def _size() -> dict:
    return {
        "length": current_app.config["LABEL_LENGTH_DOTS"],
        "height": current_app.config["LABEL_HEIGHT_DOTS"],
    }


@bp.route("/labels/item/<int:item_id>.png")
def item_label(item_id: int):
    item = items.get_item(get_db(), item_id)
    if item is None:
        abort(404)
    rotate = _rotation()
    code = items.item_code(item_id)
    try:
        image = labels.item_label(f"{base_url()}/go/{code}", item, code, rotate=rotate, **_size())
    except labels.LabelError as problem:
        abort(400, str(problem))
    suffix = f"-{rotate}" if rotate else ""
    return _png(image, f"label-{item['item_ref']}{suffix}.png")


@bp.route("/labels/component/<int:component_id>.png")
def component_label(component_id: int):
    component = stock.get_component(get_db(), component_id)
    if component is None:
        abort(404)
    rotate = _rotation()
    code = stock.component_code(component_id)
    try:
        image = labels.component_label(
            f"{base_url()}/go/{code}", component, code, rotate=rotate, **_size()
        )
    except labels.LabelError as problem:
        abort(400, str(problem))
    suffix = f"-{rotate}" if rotate else ""
    return _png(image, f"label-{code}{suffix}.png")
