"""An item either has a serial number or is said to have none. One or the other is needed."""

import re
import sqlite3

import pytest
from conftest import log_in
from test_item_pages import FILLED, add_item, page_text, post

from repair_tracker import db as dbmodule


@pytest.fixture
def signed_in(client, user):
    log_in(client)
    return client


BASE = {**FILLED, "purchase": "1", "fees": "0", "acquired_on": "2026-12-01"}


def new(client, **fields):
    return post(client, "/items/new", {**BASE, **fields})


def row(db, item_id=1):
    return db.execute(
        "SELECT serial_number, no_serial FROM items WHERE id = ?", (item_id,)
    ).fetchone()


# --- adding ---------------------------------------------------------------------------


def test_the_form_has_the_box_and_explains_it(signed_in):
    html = signed_in.get("/items/new").get_data(as_text=True)
    assert (
        '<input type="checkbox" name="no_serial" value="1"> This item has no serial number' in html
    )
    assert "One or the other is needed" in html


def test_an_item_with_a_serial_number_is_as_before(signed_in, db):
    assert new(signed_in, serial_number="SN-9").status_code == 302
    assert tuple(row(db)) == ("SN-9", 0)


def test_an_item_can_be_added_with_the_box_ticked_and_no_serial_number(signed_in, db):
    response = new(signed_in, serial_number="", no_serial="1")
    assert response.status_code == 302
    assert tuple(row(db)) == ("", 1)


def test_neither_a_serial_number_nor_the_box_is_refused_and_says_what_to_do(signed_in, db):
    for blank in ("", "   "):
        response = new(signed_in, serial_number=blank)
        assert response.status_code == 400
        assert "Enter the serial number, or tick &#39;This item has no serial number&#39;." in (
            response.get_data(as_text=True)
        )
    assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 0


def test_both_a_serial_number_and_the_box_is_refused(signed_in, db):
    response = new(signed_in, serial_number="SN-9", no_serial="1")
    assert response.status_code == 400
    assert "Clear the serial number, or untick" in response.get_data(as_text=True)
    assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 0


def test_spaces_in_the_box_count_as_no_serial_number(signed_in, db):
    assert new(signed_in, serial_number="   ", no_serial="1").status_code == 302
    assert tuple(row(db)) == ("", 1)


def test_a_refused_form_keeps_what_was_typed_and_the_tick(signed_in):
    response = new(signed_in, serial_number="SN-9", no_serial="1", make="Marantz")
    html = response.get_data(as_text=True)
    assert 'value="SN-9"' in html and 'value="Marantz"' in html and "checked" in html


@pytest.mark.parametrize("value", ["1", "on", "yes", "0"])
def test_any_value_for_the_box_means_ticked_because_an_unticked_box_sends_nothing(
    signed_in, db, value
):
    new(signed_in, serial_number="", no_serial=value)
    assert row(db)["no_serial"] == 1


def test_a_serial_number_that_is_too_long_is_still_refused_once(signed_in):
    html = new(signed_in, serial_number="x" * 81).get_data(as_text=True)
    assert html.count("must be 80 characters or fewer") == 1
    assert not re.findall(r'<span class="error">[^<]*tick', html)  # one message, not two


# --- showing it -----------------------------------------------------------------------


def test_the_item_page_says_there_is_no_serial_number(signed_in):
    new(signed_in, serial_number="", no_serial="1")
    assert "None. The item has no serial number." in page_text(signed_in, "/items/1")


def test_an_item_with_a_serial_number_shows_it_and_an_old_blank_one_shows_a_dash(signed_in, db):
    new(signed_in, serial_number="SN-9")
    html = page_text(signed_in, "/items/1")
    assert "<dt>Serial number</dt><dd>SN-9</dd>" in html
    db.execute("UPDATE items SET serial_number = '' WHERE id = 1")
    db.commit()
    assert "<dt>Serial number</dt><dd>-</dd>" in page_text(signed_in, "/items/1")


def test_the_list_says_none_for_such_an_item_and_nothing_for_an_old_blank_one(signed_in, db):
    new(signed_in, serial_number="", no_serial="1")
    new(signed_in, serial_number="SN-2")
    new(signed_in, serial_number="SN-3")
    db.execute("UPDATE items SET serial_number = '' WHERE id = 3")
    db.commit()
    html = signed_in.get("/items?sort=code&dir=asc").get_data(as_text=True)
    cells = re.findall(r"<td>([^<]*(?:<em>none</em>)?)</td>", html)
    assert "<em>none</em>" in html and html.count("<em>none</em>") == 1
    assert "SN-2" in cells


def test_blank_serial_numbers_still_sort_last_either_way(signed_in):
    new(signed_in, serial_number="", no_serial="1")
    new(signed_in, serial_number="SN-A")
    new(signed_in, serial_number="SN-B")
    for direction in ("asc", "desc"):
        html = signed_in.get(f"/items?sort=serial&dir={direction}").get_data(as_text=True)
        assert html.index("R-0001") > html.index("R-0002"), direction
        assert html.index("R-0001") > html.index("R-0003"), direction


# --- editing --------------------------------------------------------------------------


def edit(client, item_id, **fields):
    form = {**BASE, "item_ref": "202612010001", **fields}
    return post(client, f"/items/{item_id}/edit", form)


def test_the_edit_form_shows_the_tick_for_an_item_with_no_serial_number(signed_in):
    new(signed_in, serial_number="", no_serial="1")
    html = signed_in.get("/items/1/edit").get_data(as_text=True)
    assert re.search(r'name="no_serial" value="1" checked', html)
    new(signed_in, serial_number="SN-2")
    assert (
        "checked"
        not in signed_in.get("/items/2/edit")
        .get_data(as_text=True)
        .split('name="no_serial"', 1)[1]
        .split(">", 1)[0]
    )


def test_a_serial_number_can_be_swapped_for_the_box_and_back(signed_in, db):
    new(signed_in, serial_number="SN-9")
    assert edit(signed_in, 1, serial_number="", no_serial="1").status_code == 302
    assert tuple(row(db)) == ("", 1)
    assert edit(signed_in, 1, serial_number="SN-10").status_code == 302
    assert tuple(row(db)) == ("SN-10", 0)


def test_an_edit_that_leaves_neither_is_refused_and_changes_nothing(signed_in, db):
    new(signed_in, serial_number="SN-9")
    assert edit(signed_in, 1, serial_number="").status_code == 400
    assert tuple(row(db)) == ("SN-9", 0)
    new(signed_in, serial_number="", no_serial="1")
    assert edit(signed_in, 2, serial_number="x", no_serial="1").status_code == 400
    assert tuple(row(db, 2)) == ("", 1)


def test_an_old_item_with_a_blank_serial_number_must_choose_when_it_is_next_saved(signed_in, db):
    new(signed_in, serial_number="SN-9")
    db.execute("UPDATE items SET serial_number = '' WHERE id = 1")
    db.commit()
    assert edit(signed_in, 1, serial_number="").status_code == 400
    assert edit(signed_in, 1, serial_number="", no_serial="1").status_code == 302


def test_the_activity_log_says_the_box_was_changed(signed_in, db):
    new(signed_in, serial_number="SN-9")
    edit(signed_in, 1, serial_number="", no_serial="1")
    target = db.execute(
        "SELECT target FROM activity WHERE action = 'item_updated' ORDER BY id DESC"
    ).fetchone()[0]
    assert "serial_number" in target and "no_serial" in target


def test_a_sold_item_keeps_its_choice_when_other_details_are_edited(signed_in, db):
    from test_stage_pages import press, to_listed

    new(signed_in, serial_number="", no_serial="1")
    to_listed(signed_in, 1)
    press(signed_in, 1, "sold", sale="50", sold_on="2026-12-10")
    response = edit(signed_in, 1, serial_number="", no_serial="1", sale="55", sold_on="2026-12-10")
    assert response.status_code == 302 and tuple(row(db)) == ("", 1)


# --- the database ---------------------------------------------------------------------


def test_the_database_only_allows_0_or_1(signed_in, db):
    add_item(signed_in)
    for value in (2, -1, None):
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("UPDATE items SET no_serial = ? WHERE id = 1", (value,))
        db.rollback()


def test_items_from_before_the_upgrade_get_0(tmp_path):
    path = str(tmp_path / "old.db")
    dbmodule.migrate(path, target="0010")
    conn = dbmodule.connect(path)
    conn.execute("INSERT INTO users (username, password_hash) VALUES ('a', 'x')")
    conn.execute(
        "INSERT INTO items (name, make, model, serial_number, purchase_pence, fees_pence,"
        " acquired_on, created_by, item_ref) VALUES ('n', 'm', 'm', '', 0, 0, '2026-01-01', 1,"
        " '202601010001')"
    )
    conn.commit()
    conn.close()
    assert dbmodule.migrate(path, target="0011") == ["0011"]
    conn = dbmodule.connect(path)
    assert conn.execute("SELECT no_serial, serial_number FROM items").fetchone()[:] == (0, "")
    conn.close()
