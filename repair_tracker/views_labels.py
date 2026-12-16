"""Label images, and the /go/ address that opens the item or component for a code."""

from flask import Blueprint, Response, abort, current_app, redirect, request, url_for

from . import auth, items, labels, search, stock
from .db import get_db

bp = Blueprint("labels", __name__)


@bp.before_request
def _require_login():
    return auth.require_login()


def panel(kind: str, record_id: int, code: str) -> dict:
    """What an item or component page needs to show its label."""
    error = None
    try:
        labels.module_dots(code, current_app.config["LABEL_LENGTH_DOTS"])
    except labels.LabelError as problem:
        error = str(problem)
    endpoint, argument = (
        ("labels.item_label", "item_id")
        if kind == "item"
        else ("labels.component_label", "component_id")
    )
    return {"code": code, "error": error, "png": url_for(endpoint, **{argument: record_id})}


@bp.route("/go/<code>")
def go(code: str):
    """Open the item or component for a code such as R-0042, C-0107 or a 12 digit Item ID."""
    found = search.find_by_code(get_db(), code)
    if isinstance(found, tuple):
        kind, record_id = found
        if kind == "item":
            return redirect(url_for("items.show_item", item_id=record_id))
        return redirect(url_for("stock.show_component", component_id=record_id))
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
    try:
        image = labels.item_label(item, rotate=rotate, **_size())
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
        image = labels.component_label(component, code, rotate=rotate, **_size())
    except labels.LabelError as problem:
        abort(400, str(problem))
    suffix = f"-{rotate}" if rotate else ""
    return _png(image, f"label-{code}{suffix}.png")
