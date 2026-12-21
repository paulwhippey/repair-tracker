"""Label images, and the /go/ address that opens the item or component for a code."""

from pathlib import Path

from flask import (
    Blueprint,
    Response,
    abort,
    current_app,
    flash,
    g,
    redirect,
    request,
    url_for,
)

from . import activity, auth, items, labels, printer, search, settings, stock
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
    # The Print button is shown only where printing can work: this computer can open a
    # Bluetooth connection, and a printer has been set up on the Config page.
    can_print = error is None and printing_ready()
    print_endpoint = "labels.print_item" if kind == "item" else "labels.print_component"
    return {
        "code": code,
        "error": error,
        "png": url_for(endpoint, **{argument: record_id}),
        "print_url": url_for(print_endpoint, **{argument: record_id}) if can_print else None,
    }


def printing_ready() -> bool:
    return printer.supported() and settings.printer_config(get_db())[0] is not None


def lock_file() -> Path:
    return Path(current_app.config["DATABASE"]).parent / "printer.lock"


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
    try:
        image = labels.item_label(item, **_size())
    except labels.LabelError as problem:
        abort(400, str(problem))
    return _png(image, f"label-{item['item_ref']}.png")


@bp.route("/labels/component/<int:component_id>.png")
def component_label(component_id: int):
    component = stock.get_component(get_db(), component_id)
    if component is None:
        abort(404)
    code = stock.component_code(component_id)
    try:
        image = labels.component_label(component, code, **_size())
    except labels.LabelError as problem:
        abort(400, str(problem))
    return _png(image, f"label-{code}.png")


def _print(image, code: str, back: str):
    """Send a label to the printer and go back to the page it was printed from."""
    address, density = settings.printer_config(get_db())
    if not printer.supported():
        flash("This computer cannot print over Bluetooth. Printing is done by the host.", "error")
    elif address is None:
        flash("No label printer has been set up. Add one on the Config page.", "error")
    else:
        try:
            printer.print_label(address, image, lock_file(), density)
        except printer.PrinterError as problem:
            flash(str(problem), "error")
        else:
            db = get_db()
            activity.record(db, g.user["id"], "label_printed", code)
            db.commit()
            flash(f"Label {code} sent to the printer.", "success")
    return redirect(back)


@bp.route("/labels/item/<int:item_id>/print", methods=("POST",))
def print_item(item_id: int):
    item = items.get_item(get_db(), item_id)
    if item is None:
        abort(404)
    try:
        image = labels.item_label(item, **_size())
    except labels.LabelError as problem:
        flash(str(problem), "error")
        return redirect(url_for("items.show_item", item_id=item_id))
    return _print(image, item["item_ref"], url_for("items.show_item", item_id=item_id))


@bp.route("/labels/component/<int:component_id>/print", methods=("POST",))
def print_component(component_id: int):
    component = stock.get_component(get_db(), component_id)
    if component is None:
        abort(404)
    code = stock.component_code(component_id)
    try:
        image = labels.component_label(component, code, **_size())
    except labels.LabelError as problem:
        flash(str(problem), "error")
        return redirect(url_for("stock.show_component", component_id=component_id))
    return _print(image, code, url_for("stock.show_component", component_id=component_id))
