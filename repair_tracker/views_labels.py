"""Label images, and /go/<code>, which opens the item or component for a code."""

from pathlib import Path

from flask import (
    Blueprint,
    Response,
    abort,
    current_app,
    flash,
    redirect,
    request,
    url_for,
)
from flask import (
    g as request_state,
)

from . import activity, auth, items, labels, printer, search, settings, stock
from .db import get_db

blueprint = Blueprint("labels", __name__)


@blueprint.before_request
def _require_login():
    """Require a signed-in user for every page here."""
    return auth.require_login()


def panel(kind: str, record_id: int, code: str) -> dict:
    """Collect what an item or component page needs to show its label.

    kind is "item" or "component". Returns a dict: code, error, png and print_url
    (None if printing is not possible).
    """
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
    # Show the Print button only if Bluetooth works here and a printer is set up.
    can_print = error is None and printing_ready()
    print_endpoint = "labels.print_item" if kind == "item" else "labels.print_component"
    return {
        "code": code,
        "error": error,
        "png": url_for(endpoint, **{argument: record_id}),
        "print_url": url_for(print_endpoint, **{argument: record_id}) if can_print else None,
    }


def printing_ready() -> bool:
    """Return True if this computer can print over Bluetooth and a printer is set up."""
    return printer.supported() and settings.printer_config(get_db())[0] is not None


def lock_file() -> Path:
    """Return the lock file that stops two print jobs using the printer at once."""
    return Path(current_app.config["DATABASE"]).parent / "printer.lock"


@blueprint.route("/go/<code>")
def open_by_code(code: str):
    """GET /go/<code>: open the item or component for a code (R-0042, C-0107, Item ID)."""
    found = search.find_by_code(get_db(), code)
    if isinstance(found, tuple):
        kind, record_id = found
        if kind == "item":
            return redirect(url_for("items.show_item", item_id=record_id))
        return redirect(url_for("stock.show_component", component_id=record_id))
    abort(404)


def _png(image, filename: str) -> Response:
    """Return the label as a PNG response, a download if the address has ?download=1."""
    response = Response(labels.to_png(image), mimetype="image/png")
    if request.args.get("download") == "1":
        response.headers["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


def _size() -> dict:
    """Return the label size in dots as keyword arguments for the label code."""
    return {
        "length": current_app.config["LABEL_LENGTH_DOTS"],
        "height": current_app.config["LABEL_HEIGHT_DOTS"],
    }


@blueprint.route("/labels/item/<int:item_id>.png")
def item_label(item_id: int):
    """GET /labels/item/<id>.png: send the item's label. 404 if there is no item."""
    item = items.get_item(get_db(), item_id)
    if item is None:
        abort(404)
    try:
        image = labels.item_label(item, **_size())
    except labels.LabelError as problem:
        abort(400, str(problem))
    return _png(image, f"label-{item['item_ref']}.png")


@blueprint.route("/labels/component/<int:component_id>.png")
def component_label(component_id: int):
    """GET /labels/component/<id>.png: send the component's label."""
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
    """Send a label to the printer, then go back to `back`.

    code is used for the activity log and message. Problems are flashed, not raised.
    """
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
            # Printing has already happened, so save the log entry now.
            db = get_db()
            activity.record(db, request_state.user["id"], "label_printed", code)
            db.commit()
            flash(f"Label {code} sent to the printer.", "success")
    return redirect(back)


@blueprint.route("/labels/item/<int:item_id>/print", methods=("POST",))
def print_item(item_id: int):
    """POST /labels/item/<id>/print: print the item's label, then go back to the item."""
    item = items.get_item(get_db(), item_id)
    if item is None:
        abort(404)
    try:
        image = labels.item_label(item, **_size())
    except labels.LabelError as problem:
        flash(str(problem), "error")
        return redirect(url_for("items.show_item", item_id=item_id))
    return _print(image, item["item_ref"], url_for("items.show_item", item_id=item_id))


@blueprint.route("/labels/component/<int:component_id>/print", methods=("POST",))
def print_component(component_id: int):
    """POST /labels/component/<id>/print: print the component's label, then go back to it."""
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
