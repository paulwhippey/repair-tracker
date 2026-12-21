"""The Config page: the sign-in logo and about information. The logo itself is public."""

import hashlib

from flask import (
    Blueprint,
    Response,
    abort,
    flash,
    g,
    redirect,
    render_template,
    request,
    url_for,
)

from . import about, auth, branding, images
from .db import get_db

bp = Blueprint("config", __name__, url_prefix="/config")
# The logo is shown on the sign-in page, so it has to be reachable before anyone has signed in.
# It is the only page in the app that is. It holds only the processed picture.
public = Blueprint("branding", __name__)


@bp.before_request
def _require_login():
    return auth.require_login()


@bp.route("")
def show_config():
    db = get_db()
    text = about.licence_text()
    return render_template(
        "config.html",
        logo=branding.get_logo(db),
        max_mb=images.MAX_LOGO_BYTES // (1024 * 1024),
        licence=text,
        licence_name=about.licence_name(text),
        copyright=about.copyright_line(text),
        built_with=about.BUILT_WITH,
        facts=about.software_facts(db),
    )


@bp.route("/logo", methods=("POST",))
def upload_logo():
    upload = request.files.get("logo")
    if upload is None or not upload.filename:
        flash("Choose a picture to upload.", "error")
        return redirect(url_for("config.show_config"))
    # One byte more than the limit is read, so an oversized file is noticed without holding
    # all of it in memory.
    data = upload.read(images.MAX_LOGO_BYTES + 1)
    try:
        branding.set_logo(get_db(), g.user["id"], data)
    except images.LogoError as error:
        flash(str(error), "error")
    else:
        flash("Logo updated. It now shows on the sign-in page.", "success")
    return redirect(url_for("config.show_config"))


@bp.route("/logo/remove", methods=("POST",))
def remove_logo():
    if branding.remove_logo(get_db(), g.user["id"]):
        flash("Logo removed.", "success")
    else:
        flash("There is no logo to remove.", "error")
    return redirect(url_for("config.show_config"))


@public.route("/branding/logo")
def logo():
    row = branding.get_logo(get_db())
    if row is None:
        abort(404)
    response = Response(row["logo"], mimetype="image/png")
    # Even if it were not really an image, the browser must not run it as a page.
    response.headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
    # The browser keeps it but asks each time whether it changed, which costs a few bytes.
    response.headers["Cache-Control"] = "no-cache"
    response.set_etag(hashlib.sha256(row["logo"]).hexdigest())
    return response.make_conditional(request)
