import sqlite3

import pytest

from repair_tracker import items, users


@pytest.fixture
def uid(db):
    return users.create_user(db, "alice", "correct horse battery")


def make_item(db, uid, **overrides):
    values = {
        "make": "Marantz",
        "model": "2270",
        "fault": "No sound on left channel",
        "purchase_pence": 5000,
        "fees_pence": 0,
        "acquired_on": "2026-12-01",
    }
    values.update(overrides)
    return items.create_item(db, uid, values)


def test_item_code_is_padded():
    assert items.item_code(7) == "R-0007"
    assert items.item_code(12345) == "R-12345"


def test_new_item_starts_as_acquired_and_is_logged(db, uid):
    item_id = make_item(db, uid)
    assert items.get_item(db, item_id)["status"] == "acquired"
    actions = [r["action"] for r in db.execute("SELECT action FROM activity ORDER BY id")]
    assert actions[-1] == "item_created"


def test_valid_move_changes_status_and_writes_a_log_entry(db, uid):
    item_id = make_item(db, uid)
    items.change_status(db, uid, item_id, "diagnosing", expected_from="acquired")
    assert items.get_item(db, item_id)["status"] == "diagnosing"
    note = items.list_notes(db, item_id)[-1]
    assert note["kind"] == "status"
    assert note["body"] == "Status changed from Acquired to Diagnosing."
    assert note["username"] == "alice"


def test_invalid_move_changes_nothing(db, uid):
    item_id = make_item(db, uid)
    with pytest.raises(ValueError, match="cannot move from Acquired to Sold"):
        items.change_status(
            db, uid, item_id, "sold", expected_from="acquired", sale_pence=100, sold_on="2026-12-02"
        )
    assert items.get_item(db, item_id)["status"] == "acquired"
    assert items.list_notes(db, item_id) == []


def test_stale_page_is_refused(db, uid):
    # Alice and Bob both open the item while it is Acquired. Bob moves it on first.
    item_id = make_item(db, uid)
    items.change_status(db, uid, item_id, "diagnosing", expected_from="acquired")
    with pytest.raises(ValueError, match="Someone else"):
        items.change_status(db, uid, item_id, "scrapped", expected_from="acquired")
    assert items.get_item(db, item_id)["status"] == "diagnosing"


def walk_to_listed(db, uid, item_id):
    for current, new in [
        ("acquired", "diagnosing"),
        ("diagnosing", "repaired"),
        ("repaired", "listed"),
    ]:
        items.change_status(db, uid, item_id, new, expected_from=current)


def test_selling_records_price_and_date(db, uid):
    item_id = make_item(db, uid)
    walk_to_listed(db, uid, item_id)
    items.change_status(
        db, uid, item_id, "sold", expected_from="listed", sale_pence=12000, sold_on="2026-12-10"
    )
    item = items.get_item(db, item_id)
    assert (item["status"], item["sale_pence"], item["sold_on"]) == ("sold", 12000, "2026-12-10")
    assert "Sold for £120.00 on 2026-12-10" in items.list_notes(db, item_id)[-1]["body"]


def test_selling_needs_price_and_date(db, uid):
    item_id = make_item(db, uid)
    walk_to_listed(db, uid, item_id)
    with pytest.raises(ValueError, match="sale price and date"):
        items.change_status(db, uid, item_id, "sold", expected_from="listed")
    assert items.get_item(db, item_id)["status"] == "listed"


def test_sale_date_cannot_be_before_acquired_date(db, uid):
    item_id = make_item(db, uid, acquired_on="2026-12-05")
    walk_to_listed(db, uid, item_id)
    with pytest.raises(ValueError, match="before the date acquired"):
        items.change_status(
            db, uid, item_id, "sold", expected_from="listed", sale_pence=100, sold_on="2026-12-01"
        )


def test_database_itself_refuses_a_sold_item_without_a_price(db, uid):
    # Even code that skips the rules above cannot save a half-finished sale.
    item_id = make_item(db, uid)
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE items SET status = 'sold' WHERE id = ?", (item_id,))


def test_database_refuses_unknown_status_and_negative_money(db, uid):
    item_id = make_item(db, uid)
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE items SET status = 'lost' WHERE id = ?", (item_id,))
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE items SET purchase_pence = -1 WHERE id = ?", (item_id,))


def test_notes_are_kept_in_order_with_their_author(db, uid):
    item_id = make_item(db, uid)
    items.add_note(db, uid, item_id, "Checked the fuses.")
    items.add_note(db, uid, item_id, "  Found a dry joint.  ")
    bodies = [n["body"] for n in items.list_notes(db, item_id)]
    assert bodies == ["Checked the fuses.", "Found a dry joint."]


@pytest.mark.parametrize("body", ["", "   ", "x" * 5001])
def test_bad_notes_are_refused(db, uid, body):
    item_id = make_item(db, uid)
    with pytest.raises(ValueError):
        items.add_note(db, uid, item_id, body)
    assert items.list_notes(db, item_id) == []


def test_counts_and_filtering(db, uid):
    first = make_item(db, uid)
    make_item(db, uid, name="Second")
    items.change_status(db, uid, first, "diagnosing", expected_from="acquired")
    counts = items.count_by_status(db)
    assert counts["acquired"] == 1
    assert counts["diagnosing"] == 1
    assert counts["sold"] == 0
    assert [r["id"] for r in items.list_items(db, "diagnosing")] == [first]
    assert len(items.list_items(db)) == 2


def form(**overrides):
    data = {
        "make": "Roberts",
        "model": "R200",
        "serial_number": "SN-9",
        "fault": "Dead",
        "purchase": "10.00",
        "fees": "0",
        "acquired_on": "2026-12-01",
    }
    data.update(overrides)
    return data


def test_valid_form_is_cleaned():
    values, errors = items.validate_item_form(form(purchase="£12.50"))
    assert errors == {}
    assert values["purchase_pence"] == 1250
    assert values["fees_pence"] == 0


@pytest.mark.parametrize(
    ("overrides", "field"),
    [
        ({"item_ref": "123"}, "item_ref"),
        ({"item_ref": "20261301ABCD"}, "item_ref"),
        ({"make": "x" * 81}, "make"),
        ({"fault": "x" * 2001}, "fault"),
        ({"purchase": "ten"}, "purchase"),
        ({"fees": "-1"}, "fees"),
        ({"acquired_on": "yesterday"}, "acquired_on"),
        ({"acquired_on": "2026-02-30"}, "acquired_on"),
    ],
)
def test_form_errors_name_the_field(overrides, field):
    _, errors = items.validate_item_form(form(**overrides))
    assert field in errors


def test_serial_and_seal_are_stored_and_default_to_empty(db, uid):
    plain = make_item(db, uid)
    sealed = make_item(db, uid, serial_number="SN1", seal_details="Sticker 0042")
    assert (
        items.get_item(db, plain)["serial_number"],
        items.get_item(db, plain)["seal_details"],
    ) == ("", "")
    assert (
        items.get_item(db, sealed)["serial_number"],
        items.get_item(db, sealed)["seal_details"],
    ) == ("SN1", "Sticker 0042")


def test_activity_log_says_which_fields_an_edit_changed(db, uid):
    item_id = make_item(db, uid, serial_number="SN1", seal_details="Sticker 0042")
    values, _ = items.validate_item_form(
        {
            "make": "Marantz",
            "model": "2270",
            "fault": "No sound on left channel",
            "purchase": "50.00",
            "fees": "0",
            "acquired_on": "2026-12-01",
            "serial_number": "SN1",
            "seal_details": "Sticker 0099 replaced",
        }
    )
    items.update_item(db, uid, item_id, values)
    target = db.execute("SELECT target FROM activity WHERE action = 'item_updated'").fetchone()[0]
    assert target == "R-0001: seal_details"


def test_an_edit_that_changes_nothing_says_so(db, uid):
    item_id = make_item(db, uid)
    item = items.get_item(db, item_id)
    values, _ = items.validate_item_form(
        {
            "make": item["make"],
            "model": item["model"],
            "fault": item["fault"],
            "purchase": "50.00",
            "fees": "0",
            "acquired_on": item["acquired_on"],
        }
    )
    items.update_item(db, uid, item_id, values)
    target = db.execute("SELECT target FROM activity WHERE action = 'item_updated'").fetchone()[0]
    assert target == "R-0001: no changes"


def test_moving_to_the_status_it_already_has_is_refused(db, uid):
    item_id = make_item(db, uid)
    with pytest.raises(ValueError, match="already Acquired"):
        items.change_status(db, uid, item_id, "acquired", expected_from="acquired")
    assert items.list_notes(db, item_id) == []


# --- the Item ID ----------------------------------------------------------------------


@pytest.mark.parametrize("ref", ["202612110001", "202612319999", "202002290001", "199901010000"])
def test_valid_item_ids(ref):
    assert items.parse_item_ref(ref) == ref
    assert items.parse_item_ref(f"  {ref}  ") == ref


@pytest.mark.parametrize(
    "ref",
    [
        "",
        "2026121100",
        "2026121100011",
        "20261211000a",
        "2026-12-110001",
        "20261301000",
        "202613010001",
        "202602300001",
        "202302290001",
    ],
)
def test_invalid_item_ids(ref):
    with pytest.raises(ValueError):
        items.parse_item_ref(ref)


def test_item_ids_count_up_through_each_day(db, uid):
    ids = [
        items.get_item(db, make_item(db, uid, acquired_on="2026-12-01"))["item_ref"]
        for _ in range(3)
    ]
    assert ids == ["202612010001", "202612010002", "202612010003"]
    # A new day starts again at 0001, and the first day carries on from where it was.
    other = make_item(db, uid, acquired_on="2026-12-02")
    assert items.get_item(db, other)["item_ref"] == "202612020001"
    again = make_item(db, uid, acquired_on="2026-12-01")
    assert items.get_item(db, again)["item_ref"] == "202612010004"


def test_next_item_id_follows_the_highest_for_the_day_not_the_count(db, uid):
    # An ID entered by hand leaves a gap. The next one carries on after the highest.
    make_item(db, uid, acquired_on="2026-12-01", item_ref="202612010007")
    assert items.next_item_ref(db, "2026-12-01") == "202612010008"
    assert items.next_item_ref(db, "2026-12-05") == "202612050001"


def test_a_day_can_hold_at_most_9999_items(db, uid):
    make_item(db, uid, acquired_on="2026-12-01", item_ref="202612019999")
    with pytest.raises(ValueError, match="9999"):
        items.next_item_ref(db, "2026-12-01")


def test_an_item_id_typed_in_is_used_as_given(db, uid):
    item = make_item(db, uid, item_ref="201905120042")
    assert items.get_item(db, item)["item_ref"] == "201905120042"


def test_an_item_id_cannot_be_used_twice(db, uid):
    first = make_item(db, uid, item_ref="202612010005")
    with pytest.raises(ValueError, match=f"already used by {items.item_code(first)}"):
        make_item(db, uid, item_ref="202612010005")
    assert len(items.list_items(db)) == 1


def test_changing_an_item_id_is_checked_and_logged(db, uid):
    one = make_item(db, uid, item_ref="202612010001")
    two = make_item(db, uid, item_ref="202612010002")
    base = {
        "make": "Marantz",
        "model": "2270",
        "serial_number": "",
        "fault": "No sound on left channel",
        "seal_details": "",
        "purchase_pence": 5000,
        "fees_pence": 0,
        "acquired_on": "2026-12-01",
    }
    with pytest.raises(ValueError, match="already used by R-0001"):
        items.update_item(db, uid, two, {**base, "item_ref": "202612010001"})
    assert items.get_item(db, two)["item_ref"] == "202612010002"
    # Saving an item with its own ID is not a clash.
    items.update_item(db, uid, one, {**base, "item_ref": "202612010001"})
    items.update_item(db, uid, two, {**base, "item_ref": "202612010009"})
    targets = [
        r[0]
        for r in db.execute("SELECT target FROM activity WHERE action = 'item_updated' ORDER BY id")
    ]
    assert targets == ["R-0001: no changes", "R-0002: item_ref"]


def test_the_stored_name_is_make_and_model_or_the_item_id(db, uid):
    named = items.get_item(db, make_item(db, uid, make="Marantz", model="2270"))
    only_make = items.get_item(db, make_item(db, uid, make="Roberts", model=""))
    neither = items.get_item(db, make_item(db, uid, make="", model=""))
    assert named["name"] == "Marantz 2270"
    assert only_make["name"] == "Roberts"
    assert neither["name"] == neither["item_ref"]


def test_two_people_adding_items_at_once_get_different_ids(app, db, uid):
    import threading

    from repair_tracker.db import connect

    barrier = threading.Barrier(4)
    made = []

    def add():
        conn = connect(app.config["DATABASE"])
        try:
            barrier.wait()
            values, _ = items.validate_item_form(form(acquired_on="2026-12-01"))
            made.append(items.get_item(conn, items.create_item(conn, uid, values))["item_ref"])
        finally:
            conn.close()

    threads = [threading.Thread(target=add) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(made) == ["202612010001", "202612010002", "202612010003", "202612010004"]
