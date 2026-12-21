"""The Config page: the sign-in logo and about information. The logo itself is public."""

import hashlib
from pathlib import Path

from flask import (
    Blueprint,
    Response,
    abort,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    url_for,
)
from flask import (
    g as request_state,
)

from . import about, auth, branding, images, printer, settings, themes
from .db import get_db

blueprint = Blueprint("config", __name__, url_prefix="/config")
# Logo and favicon routes that work without sign-in, as the sign-in page needs them.
public = Blueprint("branding", __name__)


@blueprint.before_request
def _require_login():
    """Send people who are not signed in to the login page."""
    return auth.require_login()


@blueprint.route("")
def show_config():
    """GET /config: show the settings forms and the about information."""
    db = get_db()
    text = about.licence_text()
    address, density = settings.printer_config(db)
    return render_template(
        "config.html",
        secure=request.is_secure,
        https_enabled=current_app.config["HTTPS"],
        certificate_ready=_certificate() is not None,
        hostname=request.host,
        printer_supported=printer.supported(),
        printer_address=address,
        printer_density=density,
        printer_range=(printer.MIN_DENSITY, printer.MAX_DENSITY),
        logo=branding.get_logo(db),
        favicon=branding.get_favicon(db),
        schemes=themes.SCHEMES,
        scheme_in_use=settings.theme(db),
        max_mb=images.MAX_LOGO_BYTES // (1024 * 1024),
        licence=text,
        licence_name=about.licence_name(text),
        copyright=about.copyright_line(text),
        built_with=about.BUILT_WITH,
        facts=about.software_facts(db),
    )


def _certificate_file() -> Path:
    """Return the path of the root certificate the installer put beside the database."""
    return Path(current_app.config["DATABASE"]).parent / "https" / "root.crt"


def _certificate() -> bytes | None:
    """Return the root certificate bytes, or None if missing or not plainly a certificate."""
    try:
        data = _certificate_file().read_bytes()
    except OSError:
        return None
    text = data.strip()
    if len(data) > 20_000 or not (
        text.startswith(b"-----BEGIN CERTIFICATE-----")
        and text.endswith(b"-----END CERTIFICATE-----")
    ):
        return None
    return data


@blueprint.route("/certificate")
def certificate():
    """GET /config/certificate: download the root certificate, or 404 if there is none."""
    data = _certificate()
    if data is None:
        abort(404)
    response = Response(data, mimetype="application/x-x509-ca-cert")
    response.headers["Content-Disposition"] = 'attachment; filename="repair-tracker-root.crt"'
    return response


@blueprint.route("/logo", methods=("POST",))
def upload_logo():
    """POST /config/logo: save the uploaded picture as the sign-in logo, then go back to Config."""
    upload = request.files.get("logo")
    if upload is None or not upload.filename:
        flash("Choose a picture to upload.", "error")
        return redirect(url_for("config.show_config"))
    # Read one byte over the limit, to spot a big file without loading all of it.
    data = upload.read(images.MAX_LOGO_BYTES + 1)
    try:
        branding.set_logo(get_db(), request_state.user["id"], data)
    except images.LogoError as error:
        flash(str(error), "error")
    else:
        flash("Logo updated. It now shows on the sign-in page.", "success")
    return redirect(url_for("config.show_config"))


@blueprint.route("/logo/remove", methods=("POST",))
def remove_logo():
    """POST /config/logo/remove: delete the sign-in logo, then go back to Config."""
    if branding.remove_logo(get_db(), request_state.user["id"]):
        flash("Logo removed.", "success")
    else:
        flash("There is no logo to remove.", "error")
    return redirect(url_for("config.show_config"))


@blueprint.route("/favicon", methods=("POST",))
def upload_favicon():
    """POST /config/favicon: make the favicon from an uploaded PNG, then go back to Config."""
    upload = request.files.get("favicon")
    if upload is None or not upload.filename:
        flash("Choose a PNG picture to upload.", "error")
        return redirect(url_for("config.show_config"))
    data = upload.read(images.MAX_LOGO_BYTES + 1)
    try:
        branding.set_favicon(get_db(), request_state.user["id"], data)
    except images.LogoError as error:
        flash(str(error), "error")
    else:
        flash(
            "Favicon updated. A browser may keep showing the old one until it is reloaded.",
            "success",
        )
    return redirect(url_for("config.show_config"))


@blueprint.route("/favicon/remove", methods=("POST",))
def remove_favicon():
    """POST /config/favicon/remove: delete the favicon, then go back to Config."""
    if branding.remove_favicon(get_db(), request_state.user["id"]):
        flash("Favicon removed.", "success")
    else:
        flash("There is no favicon to remove.", "error")
    return redirect(url_for("config.show_config"))


@blueprint.route("/theme", methods=("POST",))
def save_theme():
    """POST /config/theme: set the colour scheme for everyone, then go back to Config."""
    # Form input, so check it is a known scheme.
    name = request.form.get("theme", "")
    if not themes.valid(name):
        flash("Choose one of the colour schemes shown.", "error")
        return redirect(url_for("config.show_config"))
    if name == settings.theme(get_db()):
        flash(f"{themes.SCHEMES[name][0]} is already in use.", "success")
        return redirect(url_for("config.show_config"))
    settings.put(get_db(), request_state.user["id"], themes.SETTING, name)
    flash(f"Colour scheme changed to {themes.SCHEMES[name][0]}.", "success")
    return redirect(url_for("config.show_config"))


@blueprint.route("/printer", methods=("POST",))
def save_printer():
    """POST /config/printer: save the printer address and darkness. An empty address removes it."""
    db = get_db()
    text = request.form.get("address", "").strip()
    try:
        density = printer.parse_density(request.form.get("density", ""))
        address = printer.parse_address(text) if text else None
    except ValueError as error:
        flash(str(error), "error")
        return redirect(url_for("config.show_config"))
    if address is None:
        if not settings.remove(db, request_state.user["id"], settings.PRINTER_ADDRESS):
            flash("Enter the printer's Bluetooth address.", "error")
            return redirect(url_for("config.show_config"))
        settings.put(db, request_state.user["id"], settings.PRINTER_DENSITY, str(density))
        flash("The printer has been removed.", "success")
    else:
        settings.put(db, request_state.user["id"], settings.PRINTER_ADDRESS, address)
        settings.put(db, request_state.user["id"], settings.PRINTER_DENSITY, str(density))
        flash("Printer saved. Use Check the printer to make sure it can be reached.", "success")
    return redirect(url_for("config.show_config"))


@blueprint.route("/printer/check", methods=("POST",))
def check_printer():
    """POST /config/printer/check: ask the printer how it is, without printing, and show it."""
    address, _ = settings.printer_config(get_db())
    if not printer.supported():
        flash("This computer cannot print over Bluetooth. Printing is done by the host.", "error")
    elif address is None:
        flash("No printer has been set up yet.", "error")
    else:
        # Same lock file as printing, so a check cannot collide with a print.
        lock = Path(current_app.config["DATABASE"]).parent / "printer.lock"
        try:
            result = printer.check_printer(address, lock)
        except printer.PrinterError as problem:
            flash(str(problem), "error")
        else:
            battery = ""
            if result["battery"] is not None:
                battery = (
                    f" Battery {result['battery']}%{' (charging)' if result['charging'] else ''}."
                )
            if result["problem"]:
                flash(f"The printer answered, but: {result['problem']}{battery}", "error")
            else:
                flash(f"The printer is ready.{battery}", "success")
    return redirect(url_for("config.show_config"))


@public.route("/branding/logo")
def logo():
    """GET /branding/logo (no sign-in needed): send the logo picture, or 404."""
    row = branding.get_logo(get_db())
    if row is None:
        abort(404)
    response = Response(row["logo"], mimetype="image/png")
    # Stop the browser running it as a page even if it is not an image.
    response.headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
    # The browser keeps it but checks each time whether it changed.
    response.headers["Cache-Control"] = "no-cache"
    response.set_etag(hashlib.sha256(row["logo"]).hexdigest())
    return response.make_conditional(request)


def _favicon_response(column: str, mimetype: str):
    """Return one stored favicon image (column is 'ico' or 'png'), or 404 if none."""
    row = branding.get_favicon(get_db())
    if row is None:
        abort(404)
    response = Response(row[column], mimetype=mimetype)
    response.headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
    response.headers["Cache-Control"] = "no-cache"
    # Both images share one hash, so add the column name to keep ETags different.
    response.set_etag(row["sha256"] + column)
    return response.make_conditional(request)


# Public, because browsers ask for /favicon.ico on their own, even before sign-in.
@public.route("/favicon.ico")
def favicon_ico():
    """GET /favicon.ico (no sign-in needed): send the .ico image."""
    return _favicon_response("ico", "image/x-icon")


@public.route("/branding/favicon.png")
def favicon_png():
    """GET /branding/favicon.png (no sign-in needed): send the PNG image."""
    return _favicon_response("png", "image/png")
