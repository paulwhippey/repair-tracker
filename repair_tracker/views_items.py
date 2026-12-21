"""Web pages for items, their notes and their photos."""

from datetime import date, datetime
from zoneinfo import ZoneInfo

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    send_file,
    url_for,
)
from flask import (
    g as request_state,
)

from . import (
    auth,
    documents,
    history,
    images,
    items,
    listing,
    profit,
    removal,
    sorting,
    stages,
    status,
    stock,
    views_labels,
)
from .db import get_db
from .money import parse_pounds, pence_to_input

blueprint = Blueprint("items", __name__)

MAX_PHOTOS_PER_UPLOAD = 5


@blueprint.before_request
def _require_login():
    """Send anyone who is not signed in to the login page."""
    # Runs before every page here, so a new page cannot skip the login check.
    return auth.require_login()


def _get_item_or_404(item_id: int):
    """Return the item with this id, or show a 404 page."""
    item = items.get_item(get_db(), item_id)
    if item is None:
        abort(404)
    return item


def _form_from_item(item) -> dict:
    """Return the edit form's text values from a saved item."""
    form = {
        "item_ref": item["item_ref"],
        "make": item["make"],
        "model": item["model"],
        "serial_number": item["serial_number"],
        "no_serial": "1" if item["no_serial"] else "",
        "fault": item["fault"],
        "seal_details": item["seal_details"],
        "purchase": pence_to_input(item["purchase_pence"]),
        "fees": pence_to_input(item["fees_pence"]),
        "acquired_on": item["acquired_on"],
    }
    if item["status"] == "sold":
        form["sale"] = pence_to_input(item["sale_pence"])
        form["sold_on"] = item["sold_on"]
    return form


@blueprint.route("/")
def home():
    """Redirect the site's address, /, to the Items list."""
    return redirect(url_for("items.list_items"))


@blueprint.route("/items")
def list_items():
    """GET /items: show the Items list, filtered, sorted and paged from the address.
    A bad value in the address gives a 400 error.
    """
    status_filter = request.args.get("status") or None
    if status_filter is not None and status_filter not in status.STATUSES:
        abort(400, "Unknown status.")
    try:
        column, direction = sorting.parse(request.args, listing.ITEM_COLUMNS, *listing.ITEM_DEFAULT)
    except sorting.SortError as problem:
        abort(400, str(problem))
    make = request.args.get("make", "").strip() or None
    date_from = _date_arg("from")
    date_to = _date_arg("to")
    page_text = request.args.get("page", "1")
    if not page_text.isdigit() or int(page_text) < 1:
        abort(400, "The page must be a whole number from 1.")
    db = get_db()
    backwards = bool(date_from and date_to and date_from > date_to)
    found = [] if backwards else listing.item_rows(db, status_filter)
    found = listing.filter_items(found, make, date_from, date_to)
    found = sorting.sort_rows(found, column, direction)
    shown, page, pages = listing.paginate(found, int(page_text))
    # Filters that every heading, status and page link must keep.
    filters = {
        key: value for key, value in (("make", make), ("from", date_from), ("to", date_to)) if value
    }
    sort = {"sort": column.key, "dir": direction} if "sort" in request.args else {}
    heads = sorting.headings(
        listing.ITEM_COLUMNS,
        column.key,
        direction,
        lambda **args: url_for("items.list_items", **args),
        {**({"status": status_filter} if status_filter else {}), **filters},
    )
    return render_template(
        "items/list.html",
        rows=shown,
        total=len(found),
        first=(page - 1) * listing.PAGE_SIZE + 1 if found else 0,
        last=(page - 1) * listing.PAGE_SIZE + len(shown),
        page=page,
        pages=pages,
        status_filter=status_filter,
        statuses=status.STATUSES,
        heads=heads,
        makes=listing.makes(db),
        filters=filters,
        filtered=bool(filters),
        backwards=backwards,
        # Status links keep the sort and filters, but only a sort that was chosen.
        keep={**sort, **filters},
        # Page links keep everything, including the status.
        page_args={**sort, **filters, **({"status": status_filter} if status_filter else {})},
    )


def _date_arg(name: str) -> str | None:
    """Return a date from the address, such as ?from=2026-12-01, or None. A bad date is a 400."""
    text = request.args.get(name, "").strip()
    if not text:
        return None
    try:
        return items.parse_date(text)
    except ValueError:
        abort(400, f"The {name} date must look like 2026-12-01.")


def _new_item_form(form, errors, status_code=200):
    """Show the add item form with a suggested Item ID, using the given HTTP status."""
    suggestion = items.next_item_ref(get_db(), date.today().isoformat())
    return (
        render_template(
            "items/form.html", form=form, errors=errors, item=None, suggestion=suggestion
        ),
        status_code,
    )


@blueprint.route("/items/new", methods=("GET", "POST"))
def new_item():
    """GET /items/new: show the add item form. POST: save it, then go to the item.
    Mistakes show the form again with a 400 status.
    """
    if request.method == "POST":
        values, errors = items.validate_item_form(request.form)
        if not errors:
            try:
                item_id = items.create_item(get_db(), request_state.user["id"], values)
            except ValueError as error:
                errors["item_ref"] = str(error)
            else:
                flash("Item added.", "success")
                return redirect(url_for("items.show_item", item_id=item_id))
        return _new_item_form(request.form, errors, 400)
    form = {"acquired_on": date.today().isoformat(), "purchase": "0.00", "fees": "0.00"}
    return _new_item_form(form, {})


@blueprint.route("/items/<int:item_id>")
def show_item(item_id: int):
    """GET /items/<id>: show one item, with its log, photos, parts and profit."""
    db = get_db()
    item = _get_item_or_404(item_id)
    zone = ZoneInfo(current_app.config["TIMEZONE"])
    changes = history.list_changes(db, item_id)
    bar = stages.build(item["status"], changes, datetime.now(zone).date(), zone)
    return render_template(
        "items/detail.html",
        item=item,
        code=items.item_code(item_id),
        notes=items.list_notes(db, item_id),
        photos=items.list_photos(db, item_id),
        bar=bar,
        changes=changes,
        next_statuses=status.allowed_next(item["status"]),
        today=date.today().isoformat(),
        parts=stock.list_parts_used(db, item_id),
        doc_links=documents.links_for_item(db, item_id),
        library=documents.list_documents(db),
        money=profit.summary(db, item),
        parts_editable=item["status"] in stock.PARTS_EDITABLE,
        available=[
            component for component in stock.list_components(db) if component["quantity"] > 0
        ],
        label=views_labels.panel("item", item_id, item["item_ref"]),
    )


@blueprint.route("/items/<int:item_id>/edit", methods=("GET", "POST"))
def edit_item(item_id: int):
    """GET /items/<id>/edit: show the edit form. POST: save it.
    The sale price and date can only be edited once the item is sold.
    """
    item = _get_item_or_404(item_id)
    is_sold = item["status"] == "sold"
    if request.method == "POST":
        values, errors = items.validate_item_form(request.form, is_sold=is_sold, creating=False)
        if not errors:
            try:
                items.update_item(get_db(), request_state.user["id"], item_id, values)
            except ValueError as error:
                errors["item_ref"] = str(error)
            else:
                flash("Item updated.", "success")
                return redirect(url_for("items.show_item", item_id=item_id))
        return (
            render_template("items/form.html", form=request.form, errors=errors, item=item),
            400,
        )
    return render_template("items/form.html", form=_form_from_item(item), errors={}, item=item)


@blueprint.route("/items/<int:item_id>/status", methods=("POST",))
def change_status(item_id: int):
    """POST /items/<id>/status: move an item to a new status, then show the item.
    The form sends the status the person saw, so a clash with someone else is refused.
    """
    _get_item_or_404(item_id)
    db = get_db()
    new_status = request.form.get("new_status", "")
    sale_pence = sold_on = None
    try:
        if new_status == "sold":
            sale_pence = parse_pounds(request.form.get("sale", ""))
            sold_on = items.parse_date(request.form.get("sold_on", ""))
        items.change_status(
            db,
            request_state.user["id"],
            item_id,
            new_status,
            expected_from=request.form.get("from_status", ""),
            sale_pence=sale_pence,
            sold_on=sold_on,
        )
    except ValueError as error:
        db.rollback()
        flash(str(error), "error")
        return redirect(url_for("items.show_item", item_id=item_id)), 303
    flash("Status updated.", "success")
    return redirect(url_for("items.show_item", item_id=item_id))


@blueprint.route("/items/<int:item_id>/notes", methods=("POST",))
def add_note(item_id: int):
    """POST /items/<id>/notes: add a note, then show the item."""
    _get_item_or_404(item_id)
    try:
        items.add_note(get_db(), request_state.user["id"], item_id, request.form.get("body", ""))
    except ValueError as error:
        flash(str(error), "error")
    else:
        flash("Note added.", "success")
    return redirect(url_for("items.show_item", item_id=item_id))


@blueprint.route("/items/<int:item_id>/photos", methods=("POST",))
def upload_photos(item_id: int):
    """POST /items/<id>/photos: add up to five photos, then show the item.
    Files are checked by content, not name. A bad one is skipped with a message.
    """
    _get_item_or_404(item_id)
    uploads = [file for file in request.files.getlist("photo") if file.filename]
    if not uploads:
        flash("Choose a photo to upload.", "error")
        return redirect(url_for("items.show_item", item_id=item_id))
    if len(uploads) > MAX_PHOTOS_PER_UPLOAD:
        flash(f"Upload at most {MAX_PHOTOS_PER_UPLOAD} photos at a time.", "error")
        return redirect(url_for("items.show_item", item_id=item_id))

    db = get_db()
    saved = 0
    for upload in uploads:
        # Read one byte over the limit to spot a too-big file without loading all of it.
        data = upload.read(images.MAX_PHOTO_BYTES + 1)
        if len(data) > images.MAX_PHOTO_BYTES:
            flash("A photo was larger than 10 MB and was not added.", "error")
            continue
        kind = images.detect(data)
        if kind is None:
            flash("Only JPEG, PNG and WebP photos can be added.", "error")
            continue
        ext, mime = kind
        sha = images.store(current_app.config["UPLOAD_DIR"], data, ext)
        items.add_photo(db, request_state.user["id"], item_id, sha, ext, mime, len(data))
        try:
            # Made now so the next page loads fast. If it fails, the full size photo is used.
            images.ensure_thumbnail(current_app.config["UPLOAD_DIR"], sha, ext)
        except (images.ThumbnailError, OSError):
            pass
        saved += 1
    if saved:
        flash(f"{saved} photo{'s' if saved != 1 else ''} added.", "success")
    return redirect(url_for("items.show_item", item_id=item_id))


@blueprint.route("/photos/<int:photo_id>")
def show_photo(photo_id: int):
    """GET /photos/<id>: send a photo's full size file, or a 404 page."""
    row = get_db().execute("SELECT * FROM photos WHERE id = ?", (photo_id,)).fetchone()
    if row is None:
        abort(404)
    # The path comes from the stored hash and extension, never from user text.
    path = images.path_for(current_app.config["UPLOAD_DIR"], row["sha256"], row["ext"])
    if not path.is_file():
        abort(404)
    response = send_file(path, mimetype=row["mime"])
    # Stops the browser running a non-image file as a page.
    response.headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
    return response


@blueprint.route("/photos/<int:photo_id>/delete", methods=("GET", "POST"))
def delete_photo(photo_id: int):
    """GET /photos/<id>/delete: ask to confirm. POST: delete the photo."""
    photo = removal.get_photo(get_db(), photo_id)
    if photo is None:
        abort(404)
    item_url = url_for("items.show_item", item_id=photo["item_id"])
    if request.method == "POST":
        # Commit the database delete first, then remove the file.
        _, file = removal.delete_photo(get_db(), request_state.user["id"], photo_id)
        if file is not None:
            removal.remove_photo_file(current_app.config["UPLOAD_DIR"], *file)
        flash("Photo deleted.", "success")
        return redirect(item_url)
    return render_template(
        "confirm_delete.html",
        heading="Delete this photo?",
        picture=url_for("items.show_photo_thumbnail", photo_id=photo_id),
        question=f"The photo will be taken off {photo['item_ref']}, and its file deleted.",
        lines=[],
        action=url_for("items.delete_photo", photo_id=photo_id),
        button="Yes, delete the photo",
        cancel_url=item_url,
        blocked=None,
    )


@blueprint.route("/photos/<int:photo_id>/thumb")
def show_photo_thumbnail(photo_id: int):
    """GET /photos/<id>/thumb: send a small photo, or the full size one if that fails."""
    row = get_db().execute("SELECT * FROM photos WHERE id = ?", (photo_id,)).fetchone()
    if row is None:
        abort(404)
    upload_dir = current_app.config["UPLOAD_DIR"]
    if not images.path_for(upload_dir, row["sha256"], row["ext"]).is_file():
        abort(404)
    try:
        path = images.ensure_thumbnail(upload_dir, row["sha256"], row["ext"])
    except (images.ThumbnailError, OSError):
        return redirect(url_for("items.show_photo", photo_id=photo_id))
    response = send_file(path, mimetype="image/jpeg")
    response.headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
    # The browser keeps it but rechecks each time. A changed photo has a new hash, so a new file.
    response.headers["Cache-Control"] = "private, no-cache"
    return response


@blueprint.route("/items/<int:item_id>/parts", methods=("POST",))
def add_part(item_id: int):
    """POST /items/<id>/parts: use stock on an item, then show the item."""
    _get_item_or_404(item_id)
    try:
        try:
            component_id = int(request.form.get("component_id", ""))
        except ValueError:
            raise ValueError("Choose a component.") from None
        quantity = stock.parse_quantity(request.form.get("quantity", ""), minimum=1)
        stock.use_part(get_db(), request_state.user["id"], item_id, component_id, quantity)
    except ValueError as error:
        flash(str(error), "error")
    else:
        flash("Part added to the repair.", "success")
    return redirect(url_for("items.show_item", item_id=item_id))


@blueprint.route("/items/<int:item_id>/parts/<int:line_id>/remove", methods=("POST",))
def remove_part(item_id: int, line_id: int):
    """POST /items/<id>/parts/<line>/remove: return a part to stock, then show the item.
    line_id is the row in the parts used list, not the component.
    """
    _get_item_or_404(item_id)
    try:
        stock.remove_part_line(get_db(), request_state.user["id"], item_id, line_id)
    except ValueError as error:
        flash(str(error), "error")
    else:
        flash("Part removed and returned to stock.", "success")
    return redirect(url_for("items.show_item", item_id=item_id))
