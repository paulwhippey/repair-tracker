"""Web pages for component stock."""

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from . import auth, documents, stock, views_labels
from .db import get_db
from .money import parse_pounds

bp = Blueprint("stock", __name__, url_prefix="/stock")


@bp.before_request
def _require_login():
    return auth.require_login()


def _get_component_or_404(component_id: int):
    component = stock.get_component(get_db(), component_id)
    if component is None:
        abort(404)
    return component


@bp.route("")
def list_stock():
    low_only = request.args.get("low") == "1"
    return render_template(
        "stock/list.html", rows=stock.list_components(get_db(), low_only), low_only=low_only
    )


@bp.route("/new", methods=("GET", "POST"))
def new_component():
    if request.method == "POST":
        values, errors = stock.validate_component_form(request.form, creating=True)
        if not errors:
            try:
                component_id = stock.create_component(get_db(), g.user["id"], values)
            except ValueError as error:
                errors["part_number"] = str(error)
            else:
                flash("Component added.", "success")
                return redirect(url_for("stock.show_component", component_id=component_id))
        return (
            render_template("stock/form.html", form=request.form, errors=errors, component=None),
            400,
        )
    return render_template(
        "stock/form.html",
        form={"quantity": "0", "unit_cost": "0.00", "min_quantity": "0"},
        errors={},
        component=None,
    )


@bp.route("/<int:component_id>")
def show_component(component_id: int):
    component = _get_component_or_404(component_id)
    return render_template(
        "stock/detail.html",
        component=component,
        code=stock.component_code(component_id),
        movements=stock.list_movements(get_db(), component_id),
        doc_links=documents.links_for_component(get_db(), component_id),
        library=documents.list_documents(get_db()),
        reasons=stock.REASON_LABELS,
        label=views_labels.panel("component", component_id, stock.component_code(component_id)),
    )


@bp.route("/<int:component_id>/edit", methods=("GET", "POST"))
def edit_component(component_id: int):
    component = _get_component_or_404(component_id)
    if request.method == "POST":
        values, errors = stock.validate_component_form(request.form, creating=False)
        if not errors:
            try:
                stock.update_component(get_db(), g.user["id"], component_id, values)
            except ValueError as error:
                errors["part_number"] = str(error)
            else:
                flash("Component updated.", "success")
                return redirect(url_for("stock.show_component", component_id=component_id))
        return (
            render_template(
                "stock/form.html", form=request.form, errors=errors, component=component
            ),
            400,
        )
    form = {key: component[key] for key in ("part_number", "description", "package", "location")}
    form["min_quantity"] = str(component["min_quantity"])
    return render_template("stock/form.html", form=form, errors={}, component=component)


@bp.route("/<int:component_id>/receive", methods=("POST",))
def receive(component_id: int):
    _get_component_or_404(component_id)
    db = get_db()
    try:
        quantity = stock.parse_quantity(request.form.get("quantity", ""), minimum=1)
        unit_cost = parse_pounds(request.form.get("unit_cost", "") or "0")
        stock.receive(
            db, g.user["id"], component_id, quantity, unit_cost, request.form.get("note", "")
        )
    except ValueError as error:
        flash(str(error), "error")
    else:
        flash("Stock received.", "success")
    return redirect(url_for("stock.show_component", component_id=component_id))


@bp.route("/<int:component_id>/adjust", methods=("POST",))
def adjust(component_id: int):
    _get_component_or_404(component_id)
    try:
        counted = stock.parse_quantity(request.form.get("counted", ""), "counted quantity")
        stock.adjust(get_db(), g.user["id"], component_id, counted, request.form.get("reason", ""))
    except ValueError as error:
        flash(str(error), "error")
    else:
        flash("Stock corrected.", "success")
    return redirect(url_for("stock.show_component", component_id=component_id))
