"""The delete-item command, which is the only way to delete an item."""

import pytest

from repair_tracker import documents, images, items, stock
from repair_tracker.db import connect

PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000d49444154789c6360f8cf000002020100a9c5a2c60000000049454e44ae426082"
)
PNG2 = PNG + b"\x00"  # a different file, so a different hash


def new_item(db, uid, make="Marantz", day="2026-12-01"):
    return items.create_item(
        db,
        uid,
        {
            "make": make, "model": "2270", "serial_number": "SN1", "fault": "",
            "seal_details": "", "purchase_pence": 5000, "fees_pence": 0, "acquired_on": day,
        },
    )  # fmt: skip


def new_part(db, uid, quantity=10):
    return stock.create_component(
        db,
        uid,
        {
            "part_number": "100nF", "description": "cap", "package": "0805", "location": "A1",
            "min_quantity": 0, "quantity": quantity, "unit_cost_pence": 20,
        },
    )  # fmt: skip


def add_photo(app, db, uid, item_id, data):
    sha = images.store(app.config["UPLOAD_DIR"], data, "png")
    items.add_photo(db, uid, item_id, sha, "png", "image/png", len(data))
    return images.path_for(app.config["UPLOAD_DIR"], sha, "png")


def delete(app, *args, input=None, user="alice"):
    return app.test_cli_runner().invoke(args=["delete-item", "--user", user, *args], input=input)


def count(db, table, where="1=1", args=()):
    return db.execute(f"SELECT COUNT(*) FROM {table} WHERE {where}", args).fetchone()[0]  # noqa: S608


@pytest.fixture
def uid(user, db):
    return db.execute("SELECT id FROM users").fetchone()[0]


# --- finding the item -----------------------------------------------------------------


@pytest.mark.parametrize("code", ["R-0001", "r-1", "202612010001"])
def test_an_item_is_found_by_r_code_or_item_id(app, db, uid, code):
    new_item(db, uid)
    result = delete(app, code, "--dry-run")
    assert result.exit_code == 0, result.output
    assert "Marantz 2270" in result.output


@pytest.mark.parametrize("code", ["R-0099", "202612019999"])
def test_a_code_that_matches_nothing_is_refused(app, db, uid, code):
    new_item(db, uid)
    result = delete(app, code, "--yes")
    assert result.exit_code != 0
    assert "No item has the code" in result.output
    assert count(db, "items") == 1


@pytest.mark.parametrize("code", ["hello", "R-", "12345", "X-0001"])
def test_something_that_is_not_a_code_is_refused(app, db, uid, code):
    new_item(db, uid)
    result = delete(app, code, "--yes")
    assert result.exit_code != 0
    assert "is not an item code" in result.output
    assert count(db, "items") == 1


def test_a_component_code_is_refused(app, db, uid):
    new_item(db, uid)
    new_part(db, uid)
    result = delete(app, "C-0001", "--yes")
    assert result.exit_code != 0
    assert "component code" in result.output
    assert count(db, "components") == 1


def test_a_user_is_required_and_must_exist(app, db, uid):
    new_item(db, uid)
    missing = app.test_cli_runner().invoke(args=["delete-item", "R-0001", "--yes"])
    assert missing.exit_code != 0 and "--user" in missing.output
    unknown = delete(app, "R-0001", "--yes", user="nobody")
    assert unknown.exit_code != 0 and "no user called 'nobody'" in unknown.output
    assert delete(app, "R-0001", "--yes", user="ALICE").exit_code == 0  # case does not matter


# --- confirming -----------------------------------------------------------------------


def test_a_dry_run_shows_what_would_go_and_deletes_nothing(app, db, uid):
    item = new_item(db, uid)
    items.add_note(db, uid, item, "a note")
    result = delete(app, "R-0001", "--dry-run")
    assert result.exit_code == 0
    assert "Dry run: nothing was deleted." in result.output
    assert "repair log entries" in result.output
    assert count(db, "items") == 1


def test_it_asks_for_the_item_id_and_a_wrong_answer_deletes_nothing(app, db, uid):
    new_item(db, uid)
    result = delete(app, "R-0001", input="yes\n")
    assert result.exit_code != 0
    assert "Nothing was deleted" in result.output
    assert count(db, "items") == 1


def test_nothing_is_deleted_if_it_is_not_confirmed_at_all(app, db, uid):
    new_item(db, uid)
    assert delete(app, "R-0001", input="\n").exit_code != 0
    assert delete(app, "R-0001", input="").exit_code != 0
    assert count(db, "items") == 1


def test_typing_the_item_id_deletes_it(app, db, uid):
    new_item(db, uid)
    result = delete(app, "R-0001", input="202612010001\n")
    assert result.exit_code == 0, result.output
    assert "Deleted R-0001" in result.output
    assert count(db, "items") == 0


def test_yes_skips_the_question(app, db, uid):
    new_item(db, uid)
    assert delete(app, "R-0001", "--yes").exit_code == 0
    assert count(db, "items") == 0


def test_a_sold_item_gets_a_warning(app, db, uid):
    item = new_item(db, uid)
    for old, new in [
        ("acquired", "diagnosing"),
        ("diagnosing", "repaired"),
        ("repaired", "listed"),
    ]:
        items.change_status(db, uid, item, new, old)
    items.change_status(db, uid, item, "sold", "listed", 9000, "2026-12-10")
    assert "this item was sold" in delete(app, "R-0001", "--dry-run").output


# --- what goes, and what stays --------------------------------------------------------


def test_everything_belonging_to_the_item_goes_and_other_items_stay(app, db, uid):
    gone = new_item(db, uid)
    kept = new_item(db, uid, make="Sony")
    items.add_note(db, uid, gone, "gone note")
    items.add_note(db, uid, kept, "kept note")
    items.change_status(db, uid, gone, "diagnosing", "acquired")
    documents.create_document(db, uid, {"title": "Manual", "tags": ""}, "a" * 64, 10)
    documents.add_link(db, uid, 1, item_id=gone)
    documents.add_link(db, uid, 1, item_id=kept)
    add_photo(app, db, uid, gone, PNG)

    result = delete(app, "R-0001", "--yes")
    assert result.exit_code == 0, result.output

    for table in ("notes", "status_changes", "photos", "document_links", "parts_used"):
        assert count(db, table, "item_id = ?", (gone,)) == 0, table
    assert count(db, "items", "id = ?", (gone,)) == 0
    assert count(db, "items", "id = ?", (kept,)) == 1
    assert count(db, "notes", "item_id = ?", (kept,)) > 0
    assert count(db, "document_links", "item_id = ?", (kept,)) == 1
    assert count(db, "documents") == 1  # the library document stays
    assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_the_item_no_longer_turns_up_in_search(app, db, uid):
    from repair_tracker import search

    new_item(db, uid, make="Zanussi")
    assert search.search_all(db, "zanussi")["items"]
    delete(app, "R-0001", "--yes")
    assert not search.search_all(db, "zanussi")["items"]
    assert search.find_by_code(db, "202612010001") == search.UNKNOWN_CODE


def test_the_deletion_is_logged_with_who_did_it_and_who_the_item_was(app, db, uid):
    new_item(db, uid)
    delete(app, "R-0001", "--yes")
    row = db.execute("SELECT * FROM activity WHERE action = 'item_deleted'").fetchone()
    assert row is not None
    assert row["user_id"] == uid
    assert "R-0001" in row["target"] and "202612010001" in row["target"]
    assert "Marantz" in row["target"]
    assert count(db, "activity", "action = 'item_created'") == 1  # old history is kept


# --- stock ----------------------------------------------------------------------------


def use_parts(db, uid, item, part, quantity):
    stock.use_part(db, uid, item, part, quantity)


def test_parts_go_back_into_stock_and_the_books_still_add_up(app, db, uid):
    item = new_item(db, uid)
    part = new_part(db, uid, quantity=10)
    use_parts(db, uid, item, part, 3)
    assert stock.get_component(db, part)["quantity"] == 7
    result = delete(app, "R-0001", "--yes")
    assert result.exit_code == 0, result.output
    assert stock.get_component(db, part)["quantity"] == 10
    assert stock.check_consistency(db) == []
    movements = db.execute(
        "SELECT reason, change, item_id, note FROM stock_movements ORDER BY id"
    ).fetchall()
    assert [m["reason"] for m in movements] == ["opening", "used", "returned"]
    assert all(m["item_id"] is None for m in movements)
    returned = db.execute("SELECT user_id FROM stock_movements WHERE reason = 'returned'")
    assert returned.fetchone()[0] == uid
    assert "R-0001 was deleted" in movements[-1]["note"]


def test_keep_stock_leaves_the_quantity_alone(app, db, uid):
    item = new_item(db, uid)
    part = new_part(db, uid, quantity=10)
    use_parts(db, uid, item, part, 3)
    result = delete(app, "R-0001", "--yes", "--keep-stock")
    assert result.exit_code == 0, result.output
    assert stock.get_component(db, part)["quantity"] == 7
    assert stock.check_consistency(db) == []
    assert count(db, "stock_movements", "reason = 'returned'") == 0
    assert count(db, "parts_used") == 0


def test_the_summary_says_what_happens_to_the_parts(app, db, uid):
    item = new_item(db, uid)
    use_parts(db, uid, item, new_part(db, uid), 2)
    assert "put back into stock" in delete(app, "R-0001", "--dry-run").output
    assert "stock is not changed" in delete(app, "R-0001", "--dry-run", "--keep-stock").output


def test_a_sold_items_parts_are_handled_too(app, db, uid):
    item = new_item(db, uid)
    part = new_part(db, uid)
    use_parts(db, uid, item, part, 1)
    for old, new in [
        ("acquired", "diagnosing"),
        ("diagnosing", "repaired"),
        ("repaired", "listed"),
    ]:
        items.change_status(db, uid, item, new, old)
    items.change_status(db, uid, item, "sold", "listed", 9000, "2026-12-10")
    assert delete(app, "R-0001", "--yes").exit_code == 0
    assert stock.check_consistency(db) == []


# --- photo files ----------------------------------------------------------------------


def test_a_photo_file_nobody_else_uses_is_removed_from_disk(app, db, uid):
    item = new_item(db, uid)
    path = add_photo(app, db, uid, item, PNG)
    assert path.exists()
    result = delete(app, "R-0001", "--yes")
    assert "1 photo file(s) removed" in result.output
    assert not path.exists()


def test_a_photo_file_another_item_also_uses_stays(app, db, uid):
    one, two = new_item(db, uid), new_item(db, uid, make="Sony")
    path = add_photo(app, db, uid, one, PNG)
    add_photo(app, db, uid, two, PNG)  # the same file, so the same hash
    delete(app, "R-0001", "--yes")
    assert path.exists()
    assert count(db, "photos", "item_id = ?", (two,)) == 1


def test_only_the_deleted_items_photos_go(app, db, uid):
    one, two = new_item(db, uid), new_item(db, uid, make="Sony")
    gone = add_photo(app, db, uid, one, PNG)
    kept = add_photo(app, db, uid, two, PNG2)
    delete(app, "R-0001", "--yes")
    assert not gone.exists() and kept.exists()


def test_a_missing_photo_file_does_not_stop_the_delete(app, db, uid):
    item = new_item(db, uid)
    add_photo(app, db, uid, item, PNG).unlink()
    assert delete(app, "R-0001", "--yes").exit_code == 0
    assert count(db, "items") == 0


# --- all or nothing -------------------------------------------------------------------


def test_a_failure_part_way_changes_nothing(app, db, uid, monkeypatch):
    from repair_tracker import deletion

    item = new_item(db, uid)
    part = new_part(db, uid)
    use_parts(db, uid, item, part, 2)
    items.add_note(db, uid, item, "note")
    real = deletion.activity.record

    def boom(*args, **kwargs):
        raise RuntimeError("broke at the last step")

    monkeypatch.setattr(deletion.activity, "record", boom)
    with pytest.raises(RuntimeError):
        deletion.delete_item(db, uid, item)
    monkeypatch.setattr(deletion.activity, "record", real)

    fresh = connect(app.config["DATABASE"])
    assert count(fresh, "items") == 1
    assert count(fresh, "parts_used") == 1
    assert count(fresh, "notes", "item_id = ?", (item,)) >= 1
    assert stock.get_component(fresh, part)["quantity"] == 8  # not returned
    assert stock.check_consistency(fresh) == []
    fresh.close()


def test_deleting_an_item_that_is_already_gone_is_an_error(app, db, uid):
    from repair_tracker import deletion

    item = new_item(db, uid)
    deletion.delete_item(db, uid, item)
    with pytest.raises(ValueError, match="does not exist"):
        deletion.delete_item(db, uid, item)


def test_the_consistency_checks_pass_after_a_delete(app, db, uid):
    from repair_tracker import history

    one, two = new_item(db, uid), new_item(db, uid, make="Sony")
    part = new_part(db, uid)
    use_parts(db, uid, one, part, 2)
    use_parts(db, uid, two, part, 1)
    items.change_status(db, uid, two, "diagnosing", "acquired")
    delete(app, "R-0001", "--yes")
    assert stock.check_consistency(db) == []
    assert history.check_consistency(db) == []


def test_the_web_app_has_no_way_to_delete_an_item(app):
    rules = [
        r for r in app.url_map.iter_rules() if r.rule.startswith("/items") and "delete" in r.rule
    ]
    assert rules == []
