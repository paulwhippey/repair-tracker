import pytest

from repair_tracker import documents, items, search, stock, users


@pytest.fixture
def uid(db):
    return users.create_user(db, "alice", "correct horse battery")


def make_item(db, uid, **overrides):
    values = {
        "make": "Marantz",
        "model": "2270",
        "serial_number": "",
        "fault": "",
        "seal_details": "",
        "purchase_pence": 0,
        "fees_pence": 0,
        "acquired_on": "2026-12-01",
    }
    values.update(overrides)
    return items.create_item(db, uid, values)


def make_component(db, uid, part="2N3904", **overrides):
    values = {
        "part_number": part,
        "description": "NPN transistor",
        "package": "TO-92",
        "location": "Drawer B3",
        "min_quantity": 0,
        "quantity": 10,
        "unit_cost_pence": 5,
    }
    values.update(overrides)
    return stock.create_component(db, uid, values)


def make_doc(db, uid, title="Service manual", tags="schematic,radio", sha="a"):
    return documents.create_document(db, uid, {"title": title, "tags": tags}, sha * 64, 100)


def item_ids(db, text):
    return [row["id"] for row in search.search_items(db, search.build_match(text))]


# --- turning typed text into a safe search --------------------------------------------


@pytest.mark.parametrize(
    ("typed", "expected"),
    [
        ("marantz", '"marantz"*'),
        ("  Marantz   2270 ", '"Marantz"* "2270"*'),
        ("SN-12345", '"SN"* "12345"*'),
        ("2N3904", '"2N3904"*'),
        ("dry_joint", '"dry"* "joint"*'),
    ],
)
def test_build_match(typed, expected):
    assert search.build_match(typed) == expected


@pytest.mark.parametrize("typed", ["", "   ", '"', "*", "---", "()", "^", ":::"])
def test_nothing_to_search_for(typed):
    assert search.build_match(typed) is None


@pytest.mark.parametrize(
    "typed",
    [
        '"',
        "AND",
        "OR",
        "NOT",
        "NEAR(",
        "NEAR(a b)",
        "col:x",
        "a AND",
        "(",
        ")",
        "^a",
        "a*b",
        "' OR 1=1 --",
        '"; DROP TABLE items;--',
        "\x00",
        "x" * 5000,
        "é ü 日本語",
        "a " * 100,
    ],
)
def test_odd_input_never_breaks_the_search(db, uid, typed):
    make_item(db, uid)
    search.search_all(db, typed)  # must not raise


def test_long_queries_are_cut_down():
    match = search.build_match(" ".join(f"word{i}" for i in range(50)))
    assert match.count('"*') == search.MAX_TERMS


# --- items ----------------------------------------------------------------------------


def test_items_are_found_by_each_of_their_fields(db, uid):
    item = make_item(
        db,
        uid,
        serial_number="SN-12345",
        fault="No sound on left channel",
        seal_details="Blue sticker 0042",
    )
    for typed in [
        "202612010001",
        "2026",
        "marantz",
        "MARANTZ",
        "2270",
        "sn-12345",
        "12345",
        "left channel",
        "blue sticker",
        "0042",
    ]:
        assert item_ids(db, typed) == [item], typed


def test_every_word_must_match(db, uid):
    make_item(db, uid, fault="No sound")
    assert item_ids(db, "marantz sound") == [1]
    assert item_ids(db, "marantz picture") == []


def test_words_match_the_start_of_a_word(db, uid):
    make_item(db, uid, fault="Intermittent crackling")
    assert item_ids(db, "crack") == [1]
    assert item_ids(db, "ackling") == []


def test_repair_log_entries_are_searchable_straight_away(db, uid):
    item = make_item(db, uid)
    assert item_ids(db, "joint") == []
    items.add_note(db, uid, item, "Found a dry joint on C12")
    assert item_ids(db, "joint") == [item]
    assert item_ids(db, "dry c12") == [item]


def test_words_from_details_and_log_match_together(db, uid):
    one = make_item(db, uid, make="Marantz")
    two = make_item(db, uid, make="Sony")
    items.add_note(db, uid, one, "Replaced the power transistor")
    items.add_note(db, uid, two, "Replaced the power transistor")
    assert item_ids(db, "marantz transistor") == [one]


def test_automatic_log_entries_are_searchable(db, uid):
    item = make_item(db, uid)
    comp = make_component(db, uid, part="2N3904")
    stock.use_part(db, uid, item, comp, 2)
    other = make_item(db, uid)
    assert item_ids(db, "2n3904") == [item]  # finds the repairs that used a part
    assert other not in item_ids(db, "2n3904")


def test_editing_an_item_updates_search_and_keeps_its_log(db, uid):
    item = make_item(db, uid, make="Marantz", serial_number="OLD-1")
    items.add_note(db, uid, item, "Checked the fuses")
    values, _ = items.validate_item_form(
        {
            "item_ref": "202612010001",
            "make": "Pioneer",
            "model": "SX-780",
            "serial_number": "NEW-9",
            "fault": "",
            "seal_details": "",
            "purchase": "0",
            "fees": "0",
            "acquired_on": "2026-12-01",
        },
        creating=False,
    )
    items.update_item(db, uid, item, values)
    assert item_ids(db, "marantz") == []
    assert item_ids(db, "old-1") == []
    assert item_ids(db, "pioneer") == [item]
    assert item_ids(db, "new-9") == [item]
    assert item_ids(db, "fuses") == [item]  # the log survived the edit


def test_changing_the_item_id_updates_search(db, uid):
    item = make_item(db, uid)
    values, _ = items.validate_item_form(
        {
            "item_ref": "201905120042",
            "make": "Marantz",
            "model": "2270",
            "purchase": "0",
            "fees": "0",
            "acquired_on": "2026-12-01",
        },
        creating=False,
    )
    items.update_item(db, uid, item, values)
    assert item_ids(db, "201905120042") == [item]
    assert item_ids(db, "202612010001") == []


def test_results_carry_a_highlighted_snippet(db, uid):
    make_item(db, uid, fault="Hum from the left speaker")
    (row,) = search.search_items(db, search.build_match("hum"))
    assert "\x02Hum\x03" in row["snippet"]
    assert str(search.highlight(row["snippet"])).count("<mark>Hum</mark>") == 1


def test_the_best_match_comes_first(db, uid):
    weak = make_item(db, uid, make="Roberts", fault="Looks a bit like a Marantz")
    strong = make_item(db, uid, make="Marantz", model="2270")
    assert item_ids(db, "marantz")[0] == strong
    assert weak in item_ids(db, "marantz")


def test_results_are_limited(db, uid, monkeypatch):
    monkeypatch.setattr(search, "LIMIT", 3)
    for _ in range(6):
        make_item(db, uid, make="Marantz")
    assert len(item_ids(db, "marantz")) == 3


# --- highlighting is safe -------------------------------------------------------------


def test_highlight_escapes_everything_but_its_own_tags():
    evil = "<script>alert(1)</script> \x02hit\x03 <b>bold</b>"
    shown = str(search.highlight(evil))
    assert "<script>" not in shown and "<b>" not in shown
    assert "&lt;script&gt;" in shown
    assert "<mark>hit</mark>" in shown


def test_a_marker_cannot_be_typed_into_a_search(db, uid):
    # Control characters are dropped by build_match, so they cannot fake a highlight.
    assert search.build_match("\x02hit\x03") == '"hit"*'


# --- components and documents ---------------------------------------------------------


def test_components_are_found_by_part_number_description_package_and_location(db, uid):
    comp = make_component(db, uid)
    for typed in ["2n3904", "2N39", "npn", "transistor", "to-92", "drawer b3", "b3"]:
        found = [r["id"] for r in search.search_components(db, search.build_match(typed))]
        assert found == [comp], typed


def test_editing_a_component_updates_search(db, uid):
    comp = make_component(db, uid, location="Drawer B3")
    stock.update_component(
        db,
        uid,
        comp,
        {
            "part_number": "2N3904",
            "description": "NPN",
            "package": "TO-92",
            "location": "Shelf 9",
            "min_quantity": 0,
        },
    )
    assert search.search_components(db, search.build_match("b3")) == []
    assert len(search.search_components(db, search.build_match("shelf"))) == 1


def test_documents_are_found_by_title_and_tag(db, uid):
    doc = make_doc(db, uid, title="Marantz 2270 service manual", tags="schematic,radio")
    for typed in ["marantz", "service manual", "schematic", "radio"]:
        found = [r["id"] for r in search.search_documents(db, search.build_match(typed))]
        assert found == [doc], typed


def test_editing_a_document_updates_search(db, uid):
    doc = make_doc(db, uid, title="Old title", tags="old")
    documents.update_document(db, uid, doc, {"title": "New title", "tags": "fresh"})
    assert search.search_documents(db, search.build_match("old")) == []
    assert len(search.search_documents(db, search.build_match("fresh"))) == 1


def test_search_all_gathers_every_kind(db, uid):
    make_item(db, uid, make="Marantz")
    make_component(db, uid, description="Marantz part")
    make_doc(db, uid, title="Marantz manual")
    found = search.search_all(db, "marantz")
    assert (len(found["items"]), len(found["components"]), len(found["documents"])) == (1, 1, 1)
    assert search.search_all(db, "!!!")["match"] is None


# --- the index stays in step ----------------------------------------------------------


def dump_index(db):
    tables = {"items_fts": 7, "components_fts": 4, "documents_fts": 2}
    return {
        table: db.execute(f"SELECT rowid, * FROM {table} ORDER BY rowid").fetchall()
        for table in tables
    }


def test_the_index_kept_by_triggers_matches_one_built_from_scratch(db, uid):
    item = make_item(db, uid, serial_number="SN1", seal_details="Sticker")
    other = make_item(db, uid, make="Sony")
    comp = make_component(db, uid)
    make_doc(db, uid)
    items.add_note(db, uid, item, "First note")
    stock.use_part(db, uid, item, comp, 1)
    items.change_status(db, uid, other, "diagnosing", expected_from="acquired")
    items.add_note(db, uid, other, "Second note")

    before = [[tuple(row) for row in rows] for rows in dump_index(db).values()]
    search.rebuild_index(db)
    after = [[tuple(row) for row in rows] for rows in dump_index(db).values()]
    assert before == after


def test_rebuilding_repairs_a_damaged_index(db, uid):
    make_item(db, uid, make="Marantz")
    db.execute("DELETE FROM items_fts")
    db.commit()
    assert item_ids(db, "marantz") == []
    search.rebuild_index(db)
    assert item_ids(db, "marantz") == [1]
