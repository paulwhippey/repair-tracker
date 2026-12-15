import pytest

from repair_tracker import items, listing, profit, sorting, stock, users
from repair_tracker.sorting import ASC, DESC


@pytest.fixture
def uid(db):
    return users.create_user(db, "alice", "correct horse battery")


def col(columns, key):
    return next(c for c in columns if c.key == key)


def make_item(db, uid, **overrides):
    values = {
        "make": "",
        "model": "",
        "serial_number": "",
        "fault": "",
        "seal_details": "",
        "purchase_pence": 1000,
        "fees_pence": 0,
        "acquired_on": "2026-12-01",
    }
    values.update(overrides)
    return items.create_item(db, uid, values)


def sell(db, uid, item, price, day="2026-12-10"):
    for current, new in [
        ("acquired", "diagnosing"),
        ("diagnosing", "repaired"),
        ("repaired", "listed"),
    ]:
        items.change_status(db, uid, item, new, expected_from=current)
    items.change_status(
        db, uid, item, "sold", expected_from="listed", sale_pence=price, sold_on=day
    )


def refs(rows):
    return [r["item_ref"] for r in rows]


def sorted_by(db, key, direction, status_filter=None):
    return listing.sorted_items(db, status_filter, col(listing.ITEM_COLUMNS, key), direction)


# --- items ----------------------------------------------------------------------------


def test_the_default_order_is_the_one_the_list_always_had(db, uid):
    ids = [make_item(db, uid) for _ in range(4)]
    column, direction = sorting.parse({}, listing.ITEM_COLUMNS, *listing.ITEM_DEFAULT)
    assert [r["id"] for r in listing.sorted_items(db, None, column, direction)] == ids[::-1]


def test_item_id_and_code_sort_both_ways(db, uid):
    make_item(db, uid, acquired_on="2026-12-03")
    make_item(db, uid, acquired_on="2026-12-01")
    make_item(db, uid, acquired_on="2026-12-02")
    assert refs(sorted_by(db, "item_id", ASC)) == ["202612010001", "202612020001", "202612030001"]
    assert refs(sorted_by(db, "item_id", DESC)) == ["202612030001", "202612020001", "202612010001"]
    assert [r["id"] for r in sorted_by(db, "code", ASC)] == [1, 2, 3]


def test_make_sorts_by_make_then_model_and_blanks_go_last(db, uid):
    make_item(db, uid, make="Sony", model="b")
    make_item(db, uid, make="", model="orphan")
    make_item(db, uid, make="marantz", model="2270")
    make_item(db, uid, make="Sony", model="a")
    ascending = [(r["make"], r["model"]) for r in sorted_by(db, "make", ASC)]
    assert ascending == [("marantz", "2270"), ("Sony", "a"), ("Sony", "b"), ("", "orphan")]
    descending = [(r["make"], r["model"]) for r in sorted_by(db, "make", DESC)]
    assert descending == [("Sony", "b"), ("Sony", "a"), ("marantz", "2270"), ("", "orphan")]


def test_model_sorts_as_text_so_2270_comes_before_500(db, uid):
    for model in ("500", "2270", "A1"):
        make_item(db, uid, make="x", model=model)
    assert [r["model"] for r in sorted_by(db, "model", ASC)] == ["2270", "500", "A1"]


def test_serial_number_sorts_and_blanks_go_last(db, uid):
    make_item(db, uid, serial_number="SN-9")
    make_item(db, uid, serial_number="")
    make_item(db, uid, serial_number="sn-10")
    for direction in (ASC, DESC):
        assert sorted_by(db, "serial", direction)[-1]["serial_number"] == ""
    assert [r["serial_number"] for r in sorted_by(db, "serial", ASC)][:2] == ["sn-10", "SN-9"]


def test_status_sorts_in_workflow_order_not_alphabetical(db, uid):
    scrapped = make_item(db, uid)
    items.change_status(db, uid, scrapped, "diagnosing", expected_from="acquired")
    items.change_status(db, uid, scrapped, "scrapped", expected_from="diagnosing")
    sold = make_item(db, uid)
    sell(db, uid, sold, 2000)
    listed = make_item(db, uid)
    for current, new in [
        ("acquired", "diagnosing"),
        ("diagnosing", "repaired"),
        ("repaired", "listed"),
    ]:
        items.change_status(db, uid, listed, new, expected_from=current)
    waiting = make_item(db, uid)
    items.change_status(db, uid, waiting, "diagnosing", expected_from="acquired")
    items.change_status(db, uid, waiting, "waiting_for_parts", expected_from="diagnosing")
    acquired = make_item(db, uid)

    order = [r["status"] for r in sorted_by(db, "status", ASC)]
    assert order == ["acquired", "waiting_for_parts", "listed", "sold", "scrapped"]
    # Alphabetical would have put 'listed' before 'sold' too, but 'scrapped' before 'sold'.
    assert order != sorted(order)
    assert [r["status"] for r in sorted_by(db, "status", DESC)] == order[::-1]
    assert acquired and waiting


def test_dates_sort_and_items_not_yet_sold_go_last_in_both_directions(db, uid):
    early = make_item(db, uid, acquired_on="2026-12-01")
    sell(db, uid, early, 2000, day="2026-12-05")
    late = make_item(db, uid, acquired_on="2026-12-02")
    sell(db, uid, late, 2000, day="2026-12-09")
    unsold = make_item(db, uid, acquired_on="2026-12-03")
    for direction, expected in ((ASC, [early, late, unsold]), (DESC, [late, early, unsold])):
        assert [r["id"] for r in sorted_by(db, "sold", direction)] == expected
    assert [r["id"] for r in sorted_by(db, "acquired", DESC)] == [unsold, late, early]


def test_price_sorts_as_a_number(db, uid):
    for pence in (1000, 90000, 500, 12345):
        make_item(db, uid, purchase_pence=pence)
    assert [r["purchase_pence"] for r in sorted_by(db, "price", ASC)] == [500, 1000, 12345, 90000]


def test_ties_are_broken_by_item_id_in_both_directions(db, uid):
    for _ in range(4):
        make_item(db, uid, make="Same", acquired_on="2026-12-01")
    expected = ["202612010001", "202612010002", "202612010003", "202612010004"]
    assert refs(sorted_by(db, "make", ASC)) == expected
    assert refs(sorted_by(db, "make", DESC)) == expected


def test_the_status_filter_works_with_a_sort(db, uid):
    one = make_item(db, uid, make="b")
    two = make_item(db, uid, make="a")
    make_item(db, uid, make="c")
    items.change_status(db, uid, one, "diagnosing", expected_from="acquired")
    items.change_status(db, uid, two, "diagnosing", expected_from="acquired")
    rows = sorted_by(db, "make", ASC, status_filter="diagnosing")
    assert [r["make"] for r in rows] == ["a", "b"]


# --- profit ---------------------------------------------------------------------------


def make_component(db, uid, cost=125):
    return stock.create_component(
        db,
        uid,
        {"part_number": "P", "description": "", "package": "", "location": "", "min_quantity": 0,
         "quantity": 50, "unit_cost_pence": cost},
    )  # fmt: skip


def test_the_profit_column_matches_the_item_pages_profit(db, uid):
    comp = make_component(db, uid, cost=125)
    cases = [(2000, 150, 2, 6000), (500, 0, 0, 400), (1200, 50, 7, 5000)]
    ids = []
    for purchase, fees, parts, price in cases:
        item = make_item(db, uid, purchase_pence=purchase, fees_pence=fees)
        if parts:
            stock.use_part(db, uid, item, comp, parts)
        sell(db, uid, item, price)
        ids.append(item)
    by_id = {r["id"]: r["profit_pence"] for r in sorted_by(db, "profit", ASC)}
    for item in ids:
        assert by_id[item] == profit.summary(db, items.get_item(db, item))["profit"]


def test_profit_sorts_losses_first_and_unsold_last_in_both_directions(db, uid):
    loss = make_item(db, uid, purchase_pence=5000)
    sell(db, uid, loss, 3000)
    gain = make_item(db, uid, purchase_pence=1000)
    sell(db, uid, gain, 9000)
    unsold = make_item(db, uid)
    assert [r["id"] for r in sorted_by(db, "profit", ASC)] == [loss, gain, unsold]
    assert [r["id"] for r in sorted_by(db, "profit", DESC)] == [gain, loss, unsold]
    assert [r["profit_pence"] for r in sorted_by(db, "profit", ASC)] == [-2000, 8000, None]


def test_a_scrapped_item_has_no_profit_and_sorts_last(db, uid):
    scrapped = make_item(db, uid)
    items.change_status(db, uid, scrapped, "diagnosing", expected_from="acquired")
    items.change_status(db, uid, scrapped, "scrapped", expected_from="diagnosing")
    sold = make_item(db, uid)
    sell(db, uid, sold, 3000)
    assert [r["id"] for r in sorted_by(db, "profit", DESC)] == [sold, scrapped]


# --- stock ----------------------------------------------------------------------------


def make_part(db, uid, part, location="", quantity=5, cost=10, minimum=0):
    return stock.create_component(
        db,
        uid,
        {"part_number": part, "description": "", "package": "", "location": location,
         "min_quantity": minimum, "quantity": quantity, "unit_cost_pence": cost},
    )  # fmt: skip


def test_stock_sorts_by_each_column(db, uid):
    make_part(db, uid, "resistor", location="B2", quantity=50, cost=2)
    make_part(db, uid, "Capacitor", location="", quantity=0, cost=30)
    make_part(db, uid, "diode", location="A1", quantity=7, cost=5)

    def parts(key, direction):
        column = col(listing.STOCK_COLUMNS, key)
        return [r["part_number"] for r in listing.sorted_components(db, False, column, direction)]

    assert parts("part", ASC) == ["Capacitor", "diode", "resistor"]
    assert parts("part", DESC) == ["resistor", "diode", "Capacitor"]
    assert parts("location", ASC) == ["diode", "resistor", "Capacitor"]  # no location goes last
    assert parts("location", DESC) == ["resistor", "diode", "Capacitor"]
    assert parts("stock", ASC) == ["Capacitor", "diode", "resistor"]  # 0 is a real value
    # A part with no stock has an average cost of 0, however it was entered, so it comes last.
    assert parts("cost", DESC) == ["diode", "resistor", "Capacitor"]
    assert parts("code", DESC) == ["diode", "Capacitor", "resistor"]


def test_low_stock_filter_works_with_a_sort(db, uid):
    make_part(db, uid, "b-low", quantity=1, minimum=5)
    make_part(db, uid, "a-low", quantity=2, minimum=5)
    make_part(db, uid, "plenty", quantity=99, minimum=5)
    column = col(listing.STOCK_COLUMNS, "stock")
    assert [r["part_number"] for r in listing.sorted_components(db, True, column, ASC)] == [
        "b-low",
        "a-low",
    ]


def test_stock_ties_keep_a_fixed_order(db, uid):
    for part in ("c", "a", "b"):
        make_part(db, uid, part, quantity=5)
    column = col(listing.STOCK_COLUMNS, "stock")
    for direction in (ASC, DESC):
        assert [
            r["part_number"] for r in listing.sorted_components(db, False, column, direction)
        ] == ["c", "a", "b"]


# --- documents ------------------------------------------------------------------------


def test_documents_sort_by_title_size_and_date_added(db, uid):
    from repair_tracker import documents

    for title, size, sha in (("beta", 300, "a"), ("Alpha", 100, "b"), ("charlie", 200, "c")):
        documents.create_document(db, uid, {"title": title, "tags": ""}, sha * 64, size)
    db.execute("UPDATE documents SET created_at = '2026-12-03T10:00:00Z' WHERE title = 'Alpha'")
    db.execute("UPDATE documents SET created_at = '2026-12-01T10:00:00Z' WHERE title = 'beta'")
    db.execute("UPDATE documents SET created_at = '2026-12-02T10:00:00Z' WHERE title = 'charlie'")
    db.commit()

    def titles(key, direction, tag=None):
        column = col(listing.DOCUMENT_COLUMNS, key)
        return [r["title"] for r in listing.sorted_documents(db, tag, column, direction)]

    assert titles("title", ASC) == ["Alpha", "beta", "charlie"]
    assert titles("size", DESC) == ["beta", "charlie", "Alpha"]
    assert titles("added", ASC) == ["beta", "charlie", "Alpha"]


def test_the_document_tag_filter_works_with_a_sort(db, uid):
    from repair_tracker import documents

    documents.create_document(db, uid, {"title": "b", "tags": "radio"}, "a" * 64, 5)
    documents.create_document(db, uid, {"title": "a", "tags": "radio"}, "b" * 64, 5)
    documents.create_document(db, uid, {"title": "c", "tags": "tv"}, "c" * 64, 5)
    column = col(listing.DOCUMENT_COLUMNS, "title")
    assert [r["title"] for r in listing.sorted_documents(db, "radio", column, DESC)] == ["b", "a"]
