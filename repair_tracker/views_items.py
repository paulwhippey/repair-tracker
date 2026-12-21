"""Web pages for items, their notes and their photos."""

from datetime import date, datetime
from zoneinfo import ZoneInfo

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    g,
    redirect,
    render_template,
    request,
    send_file,
    url_for,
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

bp = Blueprint("items", __name__)

MAX_PHOTOS_PER_UPLOAD = 5


@bp.before_request
def _require_login():
    # Applies to every page in this file, so a new page cannot forget to ask for a login.
    return auth.require_login()


def _get_item_or_404(item_id: int):
    item = items.get_item(get_db(), item_id)
    if item is None:
        abort(404)
    return item


def _form_from_item(item) -> dict:
    """Text for the edit form, taken from a saved item."""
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


@bp.route("/")
def home():
    """The site's address opens the Items list."""
    return redirect(url_for("items.list_items"))


@bp.route("/items")
def list_items():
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
    # What a click on a heading, a status or a page number must carry along.
    filters = {k: v for k, v in (("make", make), ("from", date_from), ("to", date_to)) if v}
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
        # The status links carry the sort and the filters with them, but only a sort that
        # was chosen, so the plain list has plain links.
        keep={**sort, **filters},
        # The page links carry everything, including the status.
        page_args={**sort, **filters, **({"status": status_filter} if status_filter else {})},
    )


def _date_arg(name: str) -> str | None:
    """A date from the address, such as ?from=2026-12-01, or None. Anything else is a 400."""
    text = request.args.get(name, "").strip()
    if not text:
        return None
    try:
        return items.parse_date(text)
    except ValueError:
        abort(400, f"The {name} date must look like 2026-12-01.")


def _new_item_form(form, errors, status_code=200):
    suggestion = items.next_item_ref(get_db(), date.today().isoformat())
    return (
        render_template(
            "items/form.html", form=form, errors=errors, item=None, suggestion=suggestion
        ),
        status_code,
    )


@bp.route("/items/new", methods=("GET", "POST"))
def new_item():
    if request.method == "POST":
        values, errors = items.validate_item_form(request.form)
        if not errors:
            try:
                item_id = items.create_item(get_db(), g.user["id"], values)
            except ValueError as error:
                errors["item_ref"] = str(error)
            else:
                flash("Item added.", "success")
                return redirect(url_for("items.show_item", item_id=item_id))
        return _new_item_form(request.form, errors, 400)
    form = {"acquired_on": date.today().isoformat(), "purchase": "0.00", "fees": "0.00"}
    return _new_item_form(form, {})


@bp.route("/items/<int:item_id>")
def show_item(item_id: int):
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
        available=[c for c in stock.list_components(db) if c["quantity"] > 0],
        label=views_labels.panel("item", item_id, item["item_ref"]),
    )


@bp.route("/items/<int:item_id>/edit", methods=("GET", "POST"))
def edit_item(item_id: int):
    item = _get_item_or_404(item_id)
    is_sold = item["status"] == "sold"
    if request.method == "POST":
        values, errors = items.validate_item_form(request.form, is_sold=is_sold, creating=False)
        if not errors:
            try:
                items.update_item(get_db(), g.user["id"], item_id, values)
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


@bp.route("/items/<int:item_id>/status", methods=("POST",))
def change_status(item_id: int):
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
            g.user["id"],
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


@bp.route("/items/<int:item_id>/notes", methods=("POST",))
def add_note(item_id: int):
    _get_item_or_404(item_id)
    try:
        items.add_note(get_db(), g.user["id"], item_id, request.form.get("body", ""))
    except ValueError as error:
        flash(str(error), "error")
    else:
        flash("Note added.", "success")
    return redirect(url_for("items.show_item", item_id=item_id))


@bp.route("/items/<int:item_id>/photos", methods=("POST",))
def upload_photos(item_id: int):
    _get_item_or_404(item_id)
    uploads = [f for f in request.files.getlist("photo") if f.filename]
    if not uploads:
        flash("Choose a photo to upload.", "error")
        return redirect(url_for("items.show_item", item_id=item_id))
    if len(uploads) > MAX_PHOTOS_PER_UPLOAD:
        flash(f"Upload at most {MAX_PHOTOS_PER_UPLOAD} photos at a time.", "error")
        return redirect(url_for("items.show_item", item_id=item_id))

    db = get_db()
    saved = 0
    for upload in uploads:
        # Read one byte more than the limit, so an oversized file is noticed without
        # holding all of it in memory.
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
        items.add_photo(db, g.user["id"], item_id, sha, ext, mime, len(data))
        try:
            # Made now so the page the person lands on loads quickly. If it cannot be, the
            # page falls back to the full size picture.
            images.ensure_thumbnail(current_app.config["UPLOAD_DIR"], sha, ext)
        except (images.ThumbnailError, OSError):
            pass
        saved += 1
    if saved:
        flash(f"{saved} photo{'s' if saved != 1 else ''} added.", "success")
    return redirect(url_for("items.show_item", item_id=item_id))


@bp.route("/photos/<int:photo_id>")
def show_photo(photo_id: int):
    row = get_db().execute("SELECT * FROM photos WHERE id = ?", (photo_id,)).fetchone()
    if row is None:
        abort(404)
    path = images.path_for(current_app.config["UPLOAD_DIR"], row["sha256"], row["ext"])
    if not path.is_file():
        abort(404)
    response = send_file(path, mimetype=row["mime"])
    # Even if a file were not really an image, the browser must not run it as a page.
    response.headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
    return response


@bp.route("/photos/<int:photo_id>/delete", methods=("GET", "POST"))
def delete_photo(photo_id: int):
    photo = removal.get_photo(get_db(), photo_id)
    if photo is None:
        abort(404)
    item_url = url_for("items.show_item", item_id=photo["item_id"])
    if request.method == "POST":
        _, file = removal.delete_photo(get_db(), g.user["id"], photo_id)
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


@bp.route("/photos/<int:photo_id>/thumb")
def show_photo_thumbnail(photo_id: int):
    """A small version of a photo. If one cannot be made, the full size photo is sent instead."""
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
    # The browser may keep it, but must ask whether it has changed each time, which costs a
    # few bytes. A thumbnail is named by the photo's hash, so a different photo is a new file.
    response.headers["Cache-Control"] = "private, no-cache"
    return response


@bp.route("/items/<int:item_id>/parts", methods=("POST",))
def add_part(item_id: int):
    _get_item_or_404(item_id)
    try:
        try:
            component_id = int(request.form.get("component_id", ""))
        except ValueError:
            raise ValueError("Choose a component.") from None
        quantity = stock.parse_quantity(request.form.get("quantity", ""), minimum=1)
        stock.use_part(get_db(), g.user["id"], item_id, component_id, quantity)
    except ValueError as error:
        flash(str(error), "error")
    else:
        flash("Part added to the repair.", "success")
    return redirect(url_for("items.show_item", item_id=item_id))


@bp.route("/items/<int:item_id>/parts/<int:line_id>/remove", methods=("POST",))
def remove_part(item_id: int, line_id: int):
    _get_item_or_404(item_id)
    try:
        stock.remove_part_line(get_db(), g.user["id"], item_id, line_id)
    except ValueError as error:
        flash(str(error), "error")
    else:
        flash("Part removed and returned to stock.", "success")
    return redirect(url_for("items.show_item", item_id=item_id))
