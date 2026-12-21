"""The Print label buttons, and the label printer panel on the Config page."""

import re

import pytest
from conftest import get_csrf_token, log_in
from test_item_pages import add_item
from test_printer import FakePrinter
from test_stock_pages import add_component

from repair_tracker import labels, printer, settings
from repair_tracker.db import connect

ADDRESS = "AA:BB:CC:DD:EE:FF"


@pytest.fixture(autouse=True)
def _no_waiting(monkeypatch):
    monkeypatch.setattr(printer, "SETTLE_SECONDS", 0)
    monkeypatch.setattr(printer, "REPLY_TIMEOUT", 0.3)


@pytest.fixture
def signed_in(client, user):
    log_in(client)
    return client


@pytest.fixture
def ready(monkeypatch, app, db, user):
    """A host that can print, with a printer set up and a pretend printer at the other end."""
    fake = FakePrinter()
    monkeypatch.setattr(printer, "supported", lambda: True)
    monkeypatch.setattr(printer, "connect_rfcomm", fake.connect)
    uid = db.execute("SELECT id FROM users").fetchone()[0]
    settings.put(db, uid, settings.PRINTER_ADDRESS, ADDRESS)
    settings.put(db, uid, settings.PRINTER_DENSITY, "8")
    return fake


def press(client, url, back):
    token = get_csrf_token(client, back)
    return client.post(url, data={"csrf_token": token}, follow_redirects=True)


def label_box(html):
    return html.split("<h2>Label</h2>", 1)[1].split("</section>", 1)[0]


# --- the button -----------------------------------------------------------------------


def test_there_is_no_button_when_no_printer_is_set_up(signed_in, monkeypatch):
    monkeypatch.setattr(printer, "supported", lambda: True)
    item = add_item(signed_in)
    html = signed_in.get(f"/items/{item}").get_data(as_text=True)
    assert "Print label" not in html
    assert f'src="/labels/item/{item}.png"' in label_box(html)


def test_there_is_no_button_on_a_computer_that_cannot_use_bluetooth(signed_in, ready, monkeypatch):
    monkeypatch.setattr(printer, "supported", lambda: False)
    item = add_item(signed_in)
    comp = add_component(signed_in)
    assert "Print label" not in signed_in.get(f"/items/{item}").get_data(as_text=True)
    assert "Print label" not in signed_in.get(f"/stock/{comp}").get_data(as_text=True)


def test_the_button_is_in_the_label_box_under_the_picture(signed_in, ready):
    item = add_item(signed_in)
    comp = add_component(signed_in)
    for url, action, picture in (
        (f"/items/{item}", f"/labels/item/{item}/print", f"/labels/item/{item}.png"),
        (f"/stock/{comp}", f"/labels/component/{comp}/print", f"/labels/component/{comp}.png"),
    ):
        box = label_box(signed_in.get(url).get_data(as_text=True))
        assert f'<form method="post" action="{action}">' in box
        assert 'name="csrf_token"' in box and '<button type="submit">Print label</button>' in box
        assert box.index(picture) < box.index("Print label")
        assert "<a " not in box and "download" not in box


def test_a_label_that_cannot_be_drawn_has_no_button(signed_in, ready, app):
    app.config["LABEL_LENGTH_DOTS"] = 150
    item = add_item(signed_in)
    html = signed_in.get(f"/items/{item}").get_data(as_text=True)
    assert "too long to make a barcode" in html and "Print label" not in html


# --- printing -------------------------------------------------------------------------


def test_pressing_the_button_sends_the_items_label_to_the_printer(signed_in, ready, db):
    item = add_item(signed_in)
    response = press(signed_in, f"/labels/item/{item}/print", f"/items/{item}")
    html = response.get_data(as_text=True)
    assert "Label 202612010001 sent to the printer." in html
    assert "<h1>202612010001" in html  # back on the item page
    assert ready.addresses == [ADDRESS]
    expected = labels.item_label({"item_ref": "202612010001"})
    assert ready.jobs == [printer.build_job(printer.head_bitmap(expected), 8)]


def test_pressing_the_button_on_a_part_prints_its_label(signed_in, ready):
    comp = add_component(signed_in, part_number="CAP-4700u-63")
    response = press(signed_in, f"/labels/component/{comp}/print", f"/stock/{comp}")
    assert "Label C-0001 sent to the printer." in response.get_data(as_text=True)
    expected = labels.component_label({"part_number": "CAP-4700u-63"}, "C-0001")
    assert ready.jobs == [printer.build_job(printer.head_bitmap(expected), 8)]


def test_the_darkness_setting_is_used(signed_in, ready, db):
    uid = db.execute("SELECT id FROM users").fetchone()[0]
    settings.put(db, uid, settings.PRINTER_DENSITY, "13")
    item = add_item(signed_in)
    press(signed_in, f"/labels/item/{item}/print", f"/items/{item}")
    assert b"DENSITY 13\r\n" in ready.jobs[0]


def test_each_print_is_logged_with_who_and_which(signed_in, ready, db):
    item = add_item(signed_in)
    press(signed_in, f"/labels/item/{item}/print", f"/items/{item}")
    row = db.execute("SELECT * FROM activity WHERE action = 'label_printed'").fetchone()
    assert row["target"] == "202612010001" and row["user_id"]


def test_the_printer_lock_file_is_in_the_data_folder(signed_in, ready, app):
    from pathlib import Path

    item = add_item(signed_in)
    press(signed_in, f"/labels/item/{item}/print", f"/items/{item}")
    assert (Path(app.config["DATABASE"]).parent / "printer.lock").exists()


@pytest.mark.parametrize(
    ("status", "words"),
    [(b"\x01", "lid is open"), (b"\x04", "no labels loaded"), (b"\x24", "out of labels")],
)
def test_a_printer_that_is_not_ready_shows_why_and_logs_nothing(
    signed_in, ready, db, status, words
):
    ready.status = status
    item = add_item(signed_in)
    html = press(signed_in, f"/labels/item/{item}/print", f"/items/{item}").get_data(as_text=True)
    assert words in html and "sent to the printer" not in html
    assert ready.jobs == []
    assert (
        db.execute("SELECT COUNT(*) FROM activity WHERE action='label_printed'").fetchone()[0] == 0
    )


def test_a_printer_that_cannot_be_reached_shows_the_reason(signed_in, ready, monkeypatch):
    def refuse(address, timeout=None):
        raise printer.PrinterError("Could not reach the printer. It did not answer in time.")

    monkeypatch.setattr(printer, "connect_rfcomm", refuse)
    item = add_item(signed_in)
    html = press(signed_in, f"/labels/item/{item}/print", f"/items/{item}").get_data(as_text=True)
    assert "Could not reach the printer. It did not answer in time." in html


def test_pressing_print_with_no_printer_or_no_bluetooth_explains_instead_of_failing(
    signed_in, monkeypatch
):
    item = add_item(signed_in)
    monkeypatch.setattr(printer, "supported", lambda: True)
    html = press(signed_in, f"/labels/item/{item}/print", f"/items/{item}").get_data(as_text=True)
    assert "No label printer has been set up" in html
    monkeypatch.setattr(printer, "supported", lambda: False)
    html = press(signed_in, f"/labels/item/{item}/print", f"/items/{item}").get_data(as_text=True)
    assert "cannot print over Bluetooth" in html


def test_an_unknown_record_is_a_404(signed_in, ready):
    token = get_csrf_token(signed_in, "/items")
    assert signed_in.post("/labels/item/99/print", data={"csrf_token": token}).status_code == 404
    assert (
        signed_in.post("/labels/component/99/print", data={"csrf_token": token}).status_code == 404
    )


def test_printing_needs_a_login_and_a_csrf_token(app, signed_in, ready):
    item = add_item(signed_in)
    visitor = app.test_client()
    token = get_csrf_token(visitor, "/login")
    response = visitor.post(f"/labels/item/{item}/print", data={"csrf_token": token})
    assert response.status_code == 302 and "/login" in response.headers["Location"]
    assert signed_in.post(f"/labels/item/{item}/print", data={}).status_code == 400
    assert ready.jobs == []


def test_printing_cannot_be_done_by_a_get_request(signed_in, ready):
    item = add_item(signed_in)
    assert signed_in.get(f"/labels/item/{item}/print").status_code == 405
    assert ready.jobs == []


# --- the Config page panel ------------------------------------------------------------


def test_the_panel_explains_when_this_computer_cannot_print(signed_in, monkeypatch):
    monkeypatch.setattr(printer, "supported", lambda: False)
    html = signed_in.get("/config").get_data(as_text=True)
    assert "<h2>Label printer</h2>" in html
    assert "cannot do that" in html and "Print label button is not shown here" in html


def test_the_panel_explains_how_it_works_on_the_host(signed_in, monkeypatch):
    monkeypatch.setattr(printer, "supported", lambda: True)
    html = signed_in.get("/config").get_data(as_text=True)
    assert "Pair it with the host first" in html and "cannot do that" not in html


def save(client, address, density="10"):
    token = get_csrf_token(client, "/config")
    return client.post(
        "/config/printer",
        data={"csrf_token": token, "address": address, "density": density},
        follow_redirects=True,
    )


def test_saving_the_address_tidies_it_and_remembers_it(signed_in, db):
    html = save(signed_in, " aa-bb-cc-dd-ee-ff ", "12").get_data(as_text=True)
    assert "Printer saved." in html
    assert settings.printer_config(db) == (ADDRESS, 12)
    assert f'value="{ADDRESS}"' in html and 'name="density" value="12"' in html


@pytest.mark.parametrize("address", ["nonsense", "AA:BB:CC:DD:EE", "AA:BB:CC:DD:EE:GG"])
def test_a_bad_address_is_refused_and_nothing_changes(signed_in, db, address):
    save(signed_in, ADDRESS, "7")
    html = save(signed_in, address, "3").get_data(as_text=True)
    assert "Bluetooth address looks like" in html
    assert settings.printer_config(db) == (ADDRESS, 7)


@pytest.mark.parametrize("density", ["0", "16", "x", ""])
def test_a_bad_darkness_is_refused_and_nothing_changes(signed_in, db, density):
    save(signed_in, ADDRESS, "7")
    html = save(signed_in, "11:22:33:44:55:66", density).get_data(as_text=True)
    assert "whole number from 1 to 15" in html
    assert settings.printer_config(db) == (ADDRESS, 7)


def test_an_empty_address_removes_the_printer(signed_in, db, monkeypatch):
    save(signed_in, ADDRESS, "7")
    html = save(signed_in, "", "9").get_data(as_text=True)
    assert "The printer has been removed." in html
    assert settings.printer_config(db) == (None, 9)
    assert "Check the printer" not in html


def test_removing_a_printer_that_is_not_there_says_so(signed_in):
    assert "Enter the printer" in save(signed_in, "", "9").get_data(as_text=True)


def test_the_check_button_only_appears_once_a_printer_is_saved(signed_in):
    assert "Check the printer" not in signed_in.get("/config").get_data(as_text=True)
    save(signed_in, ADDRESS)
    assert "Check the printer" in signed_in.get("/config").get_data(as_text=True)


def check(client):
    token = get_csrf_token(client, "/config")
    return client.post("/config/printer/check", data={"csrf_token": token}, follow_redirects=True)


def test_checking_reports_ready_and_the_battery_and_prints_nothing(signed_in, ready):
    html = check(signed_in).get_data(as_text=True)
    assert "The printer is ready. Battery 87%." in html
    assert ready.jobs == [] and [e[0] for e in ready.log] == ["status", "battery"]


def test_checking_shows_charging(signed_in, ready):
    ready.battery = b"BATTERY \x99\x01\r\n"
    assert "Battery 99% (charging)." in check(signed_in).get_data(as_text=True)


def test_checking_a_printer_with_a_problem_shows_it(signed_in, ready):
    ready.status = b"\x01"
    html = check(signed_in).get_data(as_text=True)
    assert "The printer answered, but: The printer lid is open." in html


def test_checking_when_it_cannot_be_reached(signed_in, ready, monkeypatch):
    def refuse(address, timeout=None):
        raise printer.PrinterError("Could not reach the printer. It did not answer in time.")

    monkeypatch.setattr(printer, "connect_rfcomm", refuse)
    assert "Could not reach the printer" in check(signed_in).get_data(as_text=True)


def test_checking_with_nothing_set_up_or_no_bluetooth(signed_in, monkeypatch):
    monkeypatch.setattr(printer, "supported", lambda: True)
    assert "No printer has been set up yet." in check(signed_in).get_data(as_text=True)
    monkeypatch.setattr(printer, "supported", lambda: False)
    assert "cannot print over Bluetooth" in check(signed_in).get_data(as_text=True)


def test_the_printer_forms_need_a_login_and_a_csrf_token(app, signed_in):
    visitor = app.test_client()
    token = get_csrf_token(visitor, "/login")
    for url in ("/config/printer", "/config/printer/check"):
        response = visitor.post(url, data={"csrf_token": token})
        assert response.status_code == 302 and "/login" in response.headers["Location"], url
        assert signed_in.post(url, data={}).status_code == 400, url


def test_saving_and_removing_the_printer_are_logged(signed_in, db):
    save(signed_in, ADDRESS)
    save(signed_in, "")
    actions = [
        (r["action"], r["target"])
        for r in db.execute("SELECT action, target FROM activity WHERE action LIKE 'setting_%'")
    ]
    assert ("setting_changed", "printer_address") in actions
    assert ("setting_removed", "printer_address") in actions


# --- the settings table ---------------------------------------------------------------


def test_settings_remember_replace_and_remove(db, user):
    uid = db.execute("SELECT id FROM users").fetchone()[0]
    assert settings.get(db, "x") is None and settings.get(db, "x", "fallback") == "fallback"
    settings.put(db, uid, "x", "one")
    settings.put(db, uid, "x", "two")
    assert settings.get(db, "x") == "two"
    assert db.execute("SELECT COUNT(*) FROM settings").fetchone()[0] == 1
    assert settings.remove(db, uid, "x") is True and settings.remove(db, uid, "x") is False
    assert settings.get(db, "x") is None


def test_a_garbled_darkness_in_the_database_falls_back_to_the_default(db, user):
    uid = db.execute("SELECT id FROM users").fetchone()[0]
    settings.put(db, uid, settings.PRINTER_DENSITY, "banana")
    assert settings.printer_config(db) == (None, printer.DEFAULT_DENSITY)


def test_the_database_limits_what_a_setting_can_be(db, user):
    import sqlite3

    uid = db.execute("SELECT id FROM users").fetchone()[0]
    for name, value in (("", "x"), ("n" * 65, "x"), ("ok", "v" * 501)):
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                "INSERT INTO settings (name, value, updated_by) VALUES (?, ?, ?)",
                (name, value, uid),
            )
        db.rollback()


def test_the_settings_are_in_the_backup_because_they_are_in_the_database(app, db, user, tmp_path):
    from pathlib import Path

    from repair_tracker import backup

    uid = db.execute("SELECT id FROM users").fetchone()[0]
    settings.put(db, uid, settings.PRINTER_ADDRESS, ADDRESS)
    copy = tmp_path / "copy.db"
    backup.snapshot_db(Path(app.config["DATABASE"]), copy)
    conn = connect(str(copy))
    assert conn.execute("SELECT value FROM settings").fetchone()[0] == ADDRESS
    conn.close()


def test_the_page_never_puts_the_address_anywhere_but_the_config_page(signed_in, ready):
    item = add_item(signed_in)
    for url in (f"/items/{item}", "/items", "/reports", "/host", "/login"):
        assert ADDRESS not in signed_in.get(url).get_data(as_text=True), url
    assert re.search(ADDRESS, signed_in.get("/config").get_data(as_text=True))
