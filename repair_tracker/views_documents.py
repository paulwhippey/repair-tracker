"""Pages for the PDF library and for linking documents to items and parts."""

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

from . import auth, documents, images, listing, removal, sorting
from .db import get_db

blueprint = Blueprint("documents", __name__)


@blueprint.before_request
def _require_login():
    """Send anyone not logged in to the login page."""
    return auth.require_login()


def _get_document_or_404(document_id: int):
    """Return the document, or give a 404 if it does not exist."""
    document = documents.get_document(get_db(), document_id)
    if document is None:
        abort(404)
    return document


@blueprint.route("/documents")
def list_documents():
    """GET /documents: show the library, filtered by ?tag=, sorted by ?sort= and ?dir=."""
    tag = request.args.get("tag", "").strip()
    if tag:
        try:
            tag = documents.normalise_tag(tag)
        except ValueError:
            abort(400, "Unknown tag.")
    try:
        column, direction = sorting.parse(
            request.args, listing.DOCUMENT_COLUMNS, *listing.DOCUMENT_DEFAULT
        )
    except sorting.SortError as problem:
        abort(400, str(problem))
    heads = sorting.headings(
        listing.DOCUMENT_COLUMNS,
        column.key,
        direction,
        lambda **args: url_for("documents.list_documents", **args),
        {"tag": tag} if tag else {},
    )
    # Heading links keep the tag, so sorting does not lose it.
    return render_template(
        "documents/list.html",
        rows=listing.sorted_documents(get_db(), tag or None, column, direction),
        tag=tag,
        heads=heads,
        keep={"sort": column.key, "dir": direction} if "sort" in request.args else {},
    )


@blueprint.route("/documents/new", methods=("GET", "POST"))
def new_document():
    """GET /documents/new: show the upload form. POST: add the PDF to the library."""
    if request.method == "GET":
        return render_template("documents/form.html", form={}, errors={}, document=None)

    values, errors = documents.validate_form(request.form)
    upload = request.files.get("pdf")
    data = b""
    if upload is None or not upload.filename:
        errors["pdf"] = "Choose a PDF to upload."
    else:
        # Read one byte over the limit, to spot a big file without loading all of it.
        data = upload.read(documents.MAX_PDF_BYTES + 1)
        if len(data) > documents.MAX_PDF_BYTES:
            errors["pdf"] = "That file is larger than 50 MB."
        elif not documents.is_pdf(data):
            errors["pdf"] = "Only PDF files can be added."
    if errors:
        return render_template(
            "documents/form.html", form=request.form, errors=errors, document=None
        ), 400

    db = get_db()
    # Stored under its hash, so the same PDF is saved once.
    sha = images.store(current_app.config["UPLOAD_DIR"], data, "pdf", folder="documents")
    try:
        document_id = documents.create_document(
            db, request_state.user["id"], values, sha, len(data)
        )
    except documents.DuplicateDocument as duplicate:
        flash("That PDF is already in the library.", "error")
        return redirect(url_for("documents.show_document", document_id=duplicate.existing_id))
    flash("Document added.", "success")
    return redirect(url_for("documents.show_document", document_id=document_id))


@blueprint.route("/documents/<int:document_id>")
def show_document(document_id: int):
    """GET /documents/<id>: show one document and what it is linked to."""
    document = _get_document_or_404(document_id)
    return render_template(
        "documents/detail.html",
        document=document,
        links=documents.links_for_document(get_db(), document_id),
    )


@blueprint.route("/documents/<int:document_id>/delete", methods=("GET", "POST"))
def delete_document(document_id: int):
    """GET /documents/<id>/delete: ask to confirm. POST: delete the document and its file."""
    document = _get_document_or_404(document_id)
    # Where Cancel goes back to.
    here = url_for("documents.show_document", document_id=document_id)
    if request.method == "POST":
        sha = removal.delete_document(get_db(), request_state.user["id"], document_id)
        removal.remove_document_file(current_app.config["UPLOAD_DIR"], sha)
        flash(f"Deleted the document {document['title']}.", "success")
        return redirect(url_for("documents.list_documents"))
    impact = removal.document_impact(get_db(), document_id)
    lines = [
        f"The PDF file and its title and tags ({document['title']}) will be deleted.",
        f"Its links to {impact['items']} item{'s' if impact['items'] != 1 else ''} and "
        f"{impact['components']} part{'s' if impact['components'] != 1 else ''} will be removed.",
        f"{impact['log_entries']} repair log entr{'ies' if impact['log_entries'] != 1 else 'y'} "
        "that opened it will stay, without the link, and each item it was linked to gets a "
        "line saying it was deleted.",
    ]
    return render_template(
        "confirm_delete.html",
        heading="Delete this document?",
        picture=None,
        question=f"Delete {document['title']} from the library?",  # nosec B608: words, not SQL
        lines=lines,
        action=url_for("documents.delete_document", document_id=document_id),
        button="Yes, delete the document",
        cancel_url=here,
        blocked=None,
    )


@blueprint.route("/documents/<int:document_id>/edit", methods=("GET", "POST"))
def edit_document(document_id: int):
    """GET /documents/<id>/edit: show the form. POST: save the title and tags."""
    document = _get_document_or_404(document_id)
    if request.method == "POST":
        values, errors = documents.validate_form(request.form)
        if not errors:
            documents.update_document(get_db(), request_state.user["id"], document_id, values)
            flash("Document updated.", "success")
            return redirect(url_for("documents.show_document", document_id=document_id))
        return render_template(
            "documents/form.html", form=request.form, errors=errors, document=document
        ), 400
    form = {"title": document["title"], "tags": document["tags"].replace(",", ", ")}
    return render_template("documents/form.html", form=form, errors={}, document=document)


@blueprint.route("/documents/<int:document_id>/file")
def document_file(document_id: int):
    """GET /documents/<id>/file: send the PDF. ?download=1 makes the browser save it."""
    document = _get_document_or_404(document_id)
    path = images.path_for(
        current_app.config["UPLOAD_DIR"], document["sha256"], "pdf", folder="documents"
    )
    # The record can exist without its file, e.g. after a restore without uploads.
    if not path.is_file():
        abort(404)
    response = send_file(
        path,
        mimetype="application/pdf",
        as_attachment=request.args.get("download") == "1",
        download_name=f"{documents.slug(document['title'])}.pdf",
    )
    # Allow nothing. Not "sandbox", because Chrome's PDF viewer fails in a sandbox.
    response.headers["Content-Security-Policy"] = "default-src 'none'"
    return response


def _add_link(**target):
    """Link the form's chosen document to the target, and flash the result.
    target is item_id=... or component_id=..., passed to documents.add_link.
    """
    document_id = request.form.get("document_id", "")
    try:
        # isdigit rejects blanks and negatives before int().
        if not document_id.isdigit():
            raise ValueError("Choose a document.")
        documents.add_link(
            get_db(),
            request_state.user["id"],
            int(document_id),
            page=documents.parse_page(request.form.get("page", "")),
            note=request.form.get("note", ""),
            **target,
        )
    except ValueError as error:
        flash(str(error), "error")
    else:
        flash("Document linked.", "success")


@blueprint.route("/items/<int:item_id>/documents", methods=("POST",))
def link_to_item(item_id: int):
    """POST /items/<id>/documents: link a library document to an item, then go back to it."""
    # Imported here, not at the top, to avoid a circular import.
    from . import items

    if items.get_item(get_db(), item_id) is None:
        abort(404)
    _add_link(item_id=item_id)
    return redirect(url_for("items.show_item", item_id=item_id))


@blueprint.route("/stock/<int:component_id>/documents", methods=("POST",))
def link_to_component(component_id: int):
    """POST /stock/<id>/documents: link a library document to a part, then go back to it."""
    # Imported here, not at the top, to avoid a circular import.
    from . import stock

    if stock.get_component(get_db(), component_id) is None:
        abort(404)
    _add_link(component_id=component_id)
    return redirect(url_for("stock.show_component", component_id=component_id))


@blueprint.route("/documents/links/<int:link_id>/remove", methods=("POST",))
def remove_link(link_id: int):
    """POST /documents/links/<id>/remove: remove a link, then show its item or part."""
    try:
        link = documents.remove_link(get_db(), request_state.user["id"], link_id)
    except ValueError:
        abort(404)
    flash("Link removed.", "success")
    if link["item_id"] is not None:
        return redirect(url_for("items.show_item", item_id=link["item_id"]))
    return redirect(url_for("stock.show_component", component_id=link["component_id"]))
