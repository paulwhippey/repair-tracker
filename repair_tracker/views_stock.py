"""Web pages for component stock."""

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from . import auth, documents, listing, removal, sorting, stock, views_labels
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
    try:
        column, direction = sorting.parse(
            request.args, listing.STOCK_COLUMNS, *listing.STOCK_DEFAULT
        )
    except sorting.SortError as problem:
        abort(400, str(problem))
    heads = sorting.headings(
        listing.STOCK_COLUMNS,
        column.key,
        direction,
        lambda **args: url_for("stock.list_stock", **args),
        {"low": 1} if low_only else {},
    )
    return render_template(
        "stock/list.html",
        rows=listing.sorted_components(get_db(), low_only, column, direction),
        low_only=low_only,
        heads=heads,
        keep={"sort": column.key, "dir": direction} if "sort" in request.args else {},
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


@bp.route("/<int:component_id>/delete", methods=("GET", "POST"))
def delete_component(component_id: int):
    component = _get_component_or_404(component_id)
    here = url_for("stock.show_component", component_id=component_id)
    code = stock.component_code(component_id)
    if request.method == "POST":
        try:
            removal.delete_component(get_db(), g.user["id"], component_id)
        except ValueError as problem:
            flash(str(problem), "error")
            return redirect(here)
        flash(f"Deleted {code} {component['part_number']}.", "success")
        return redirect(url_for("stock.list_stock"))
    blocked = removal.component_blocker(get_db(), component_id)
    impact = removal.component_impact(get_db(), component_id)
    lines = [
        f"{component['quantity']} in stock, and its {impact['movements']} stock "
        f"movement{'s' if impact['movements'] != 1 else ''}, will be deleted. Money it counted "
        "as bought in the reports goes with it.",
        f"{impact['links']} document link{'s' if impact['links'] != 1 else ''} will be removed. "
        "The documents themselves stay in the library.",
    ]
    return render_template(
        "confirm_delete.html",
        heading="Delete this part?",
        picture=None,
        question=f"Delete {code} {component['part_number']}? It has never been used on a repair.",
        lines=lines,
        action=url_for("stock.delete_component", component_id=component_id),
        button="Yes, delete the part",
        cancel_url=here,
        blocked=blocked,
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
