import sqlite3

import pytest

from repair_tracker import items, profit, stock, users


@pytest.fixture
def uid(db):
    return users.create_user(db, "alice", "correct horse battery")


def make_item(db, uid, purchase=5000, fees=0):
    return items.create_item(
        db,
        uid,
        {
            "name": "Radio",
            "make": "",
            "model": "",
            "fault": "",
            "purchase_pence": purchase,
            "fees_pence": fees,
            "acquired_on": "2026-12-01",
        },
    )


def make_component(db, uid, part="100nF", quantity=10, cost=20, minimum=0, **extra):
    values = {
        "part_number": part,
        "description": "",
        "package": "",
        "location": "",
        "min_quantity": minimum,
        "quantity": quantity,
        "unit_cost_pence": cost,
    }
    values.update(extra)
    return stock.create_component(db, uid, values)


def quantity(db, component_id):
    return stock.get_component(db, component_id)["quantity"]


# --- the average cost -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("old_qty", "old_avg", "add_qty", "add_cost", "expected"),
    [
        (10, 20, 10, 40, 30),  # the example in the docstring
        (0, 0, 5, 100, 100),  # first stock sets the cost
        (10, 100, 0, 0, 100),  # nothing added changes nothing
        (0, 0, 0, 0, 0),  # nothing at all
        (3, 10, 1, 11, 10),  # 41/4 = 10.25, rounds down
        (1, 10, 1, 11, 11),  # 21/2 = 10.5, rounds half up
        (2, 10, 1, 12, 11),  # 32/3 = 10.67, rounds up
    ],
)
def test_weighted_average(old_qty, old_avg, add_qty, add_cost, expected):
    assert stock.weighted_average(old_qty, old_avg, add_qty, add_cost) == expected


@pytest.mark.parametrize(
    ("text", "expected"), [("0", 0), ("12", 12), (" 7 ", 7), ("1000000", 1_000_000)]
)
def test_parse_quantity_accepts_whole_numbers(text, expected):
    assert stock.parse_quantity(text) == expected


@pytest.mark.parametrize("text", ["", "-1", "1.5", "abc", "1e3", "1000001", "12345678"])
def test_parse_quantity_refuses_the_rest(text):
    with pytest.raises(ValueError):
        stock.parse_quantity(text)


# --- components -----------------------------------------------------------------------


def test_new_component_with_opening_stock_writes_a_movement(db, uid):
    cid = make_component(db, uid, quantity=10, cost=25)
    component = stock.get_component(db, cid)
    assert (component["quantity"], component["avg_cost_pence"]) == (10, 25)
    movement = stock.list_movements(db, cid)[0]
    assert (movement["change"], movement["reason"], movement["unit_cost_pence"]) == (
        10,
        "opening",
        25,
    )


def test_new_component_with_no_stock_has_no_movement(db, uid):
    cid = make_component(db, uid, quantity=0, cost=99)
    assert stock.list_movements(db, cid) == []
    assert stock.get_component(db, cid)["avg_cost_pence"] == 0


def test_part_numbers_are_unique_ignoring_case(db, uid):
    make_component(db, uid, part="2N3904")
    with pytest.raises(ValueError, match="already exists"):
        make_component(db, uid, part="2n3904")
    assert len(stock.list_components(db)) == 1


def test_renaming_to_an_existing_part_number_is_refused(db, uid):
    make_component(db, uid, part="A")
    other = make_component(db, uid, part="B")
    values = {
        "part_number": "a",
        "description": "",
        "package": "",
        "location": "",
        "min_quantity": 0,
    }
    with pytest.raises(ValueError, match="already exists"):
        stock.update_component(db, uid, other, values)
    assert stock.get_component(db, other)["part_number"] == "B"


def test_component_code():
    assert stock.component_code(7) == "C-0007"


# --- receiving and counting -----------------------------------------------------------


def test_receiving_adds_stock_and_updates_the_average(db, uid):
    cid = make_component(db, uid, quantity=10, cost=20)
    stock.receive(db, uid, cid, 10, 40, "Order 123")
    component = stock.get_component(db, cid)
    assert (component["quantity"], component["avg_cost_pence"]) == (20, 30)
    movement = stock.list_movements(db, cid)[0]
    assert (movement["reason"], movement["change"], movement["note"]) == (
        "received",
        10,
        "Order 123",
    )


def test_receiving_into_empty_stock_takes_the_new_cost(db, uid):
    cid = make_component(db, uid, quantity=0)
    stock.receive(db, uid, cid, 4, 75)
    assert stock.get_component(db, cid)["avg_cost_pence"] == 75


def test_receiving_refuses_nonsense(db, uid):
    cid = make_component(db, uid, quantity=5)
    with pytest.raises(ValueError):
        stock.receive(db, uid, cid, 0, 10)
    with pytest.raises(ValueError, match="above the maximum"):
        stock.receive(db, uid, cid, stock.MAX_QUANTITY, 10)
    with pytest.raises(ValueError, match="does not exist"):
        stock.receive(db, uid, 999, 1, 10)
    assert quantity(db, cid) == 5


def test_stock_check_up_and_down(db, uid):
    cid = make_component(db, uid, quantity=10)
    stock.adjust(db, uid, cid, 7, "Dropped three down the back of the bench")
    assert quantity(db, cid) == 7
    stock.adjust(db, uid, cid, 12, "Found a bag")
    assert quantity(db, cid) == 12
    changes = [m["change"] for m in stock.list_movements(db, cid)]
    assert changes == [5, -3, 10]  # newest first


def test_stock_check_needs_a_reason_and_a_difference(db, uid):
    cid = make_component(db, uid, quantity=10)
    with pytest.raises(ValueError, match="reason"):
        stock.adjust(db, uid, cid, 8, "  ")
    with pytest.raises(ValueError, match="already 10"):
        stock.adjust(db, uid, cid, 10, "Counted again")
    assert quantity(db, cid) == 10


def test_stock_check_does_not_change_the_average_cost(db, uid):
    cid = make_component(db, uid, quantity=10, cost=20)
    stock.adjust(db, uid, cid, 20, "Found more")
    assert stock.get_component(db, cid)["avg_cost_pence"] == 20


# --- using parts ----------------------------------------------------------------------


def test_using_a_part_takes_stock_copies_the_cost_and_logs_it(db, uid):
    cid = make_component(db, uid, part="100nF", quantity=10, cost=20, description="Ceramic cap")
    item = make_item(db, uid)
    stock.use_part(db, uid, item, cid, 3)

    assert quantity(db, cid) == 7
    line = stock.list_parts_used(db, item)[0]
    assert (line["qty"], line["unit_cost_pence"]) == (3, 20)
    movement = stock.list_movements(db, cid)[0]
    assert (movement["change"], movement["reason"], movement["item_id"]) == (-3, "used", item)
    entry = items.list_notes(db, item)[-1]
    assert (entry["kind"], entry["body"]) == ("parts", "Used 3 x 100nF (Ceramic cap).")
    assert stock.parts_cost(db, item) == 60


def test_using_more_than_is_held_changes_nothing(db, uid):
    cid = make_component(db, uid, quantity=2)
    item = make_item(db, uid)
    with pytest.raises(ValueError, match="Not enough stock. Only 2 of 100nF left"):
        stock.use_part(db, uid, item, cid, 3)
    assert quantity(db, cid) == 2
    assert stock.list_parts_used(db, item) == []
    assert len(stock.list_movements(db, cid)) == 1  # just the opening stock
    assert items.list_notes(db, item) == []


def test_using_every_last_part_is_allowed(db, uid):
    cid = make_component(db, uid, quantity=2)
    stock.use_part(db, uid, make_item(db, uid), cid, 2)
    assert quantity(db, cid) == 0


def test_database_refuses_negative_stock_whatever_the_code_does(db, uid):
    cid = make_component(db, uid, quantity=1)
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE components SET quantity = -1 WHERE id = ?", (cid,))


def test_later_price_changes_do_not_alter_a_past_repair(db, uid):
    cid = make_component(db, uid, quantity=10, cost=20)
    item = make_item(db, uid)
    stock.use_part(db, uid, item, cid, 5)
    stock.receive(db, uid, cid, 100, 500)  # a very expensive delivery
    assert stock.get_component(db, cid)["avg_cost_pence"] > 20
    assert stock.parts_cost(db, item) == 100  # still 5 x 20p


def test_using_parts_needs_a_real_item_component_and_quantity(db, uid):
    cid = make_component(db, uid)
    item = make_item(db, uid)
    with pytest.raises(ValueError, match="item does not exist"):
        stock.use_part(db, uid, 999, cid, 1)
    with pytest.raises(ValueError, match="component does not exist"):
        stock.use_part(db, uid, item, 999, 1)
    with pytest.raises(ValueError, match="at least one"):
        stock.use_part(db, uid, item, cid, 0)
    assert quantity(db, cid) == 10


@pytest.mark.parametrize("final", ["sold", "scrapped"])
def test_parts_are_locked_once_an_item_is_finished(db, uid, final):
    cid = make_component(db, uid)
    item = make_item(db, uid)
    stock.use_part(db, uid, item, cid, 1)
    if final == "sold":
        db.execute(
            "UPDATE items SET status = 'sold', sale_pence = 100, sold_on = '2026-12-05'"
            " WHERE id = ?",
            (item,),
        )
    else:
        db.execute("UPDATE items SET status = 'scrapped' WHERE id = ?", (item,))
    db.commit()
    with pytest.raises(ValueError, match="sold or scrapped"):
        stock.use_part(db, uid, item, cid, 1)
    line = stock.list_parts_used(db, item)[0]
    with pytest.raises(ValueError, match="sold or scrapped"):
        stock.remove_part_line(db, uid, item, line["id"])
    assert quantity(db, cid) == 9


def test_removing_a_part_puts_it_back_and_says_so(db, uid):
    cid = make_component(db, uid, quantity=10)
    item = make_item(db, uid)
    stock.use_part(db, uid, item, cid, 4)
    line = stock.list_parts_used(db, item)[0]
    stock.remove_part_line(db, uid, item, line["id"])

    assert quantity(db, cid) == 10
    assert stock.list_parts_used(db, item) == []
    assert stock.parts_cost(db, item) == 0
    movement = stock.list_movements(db, cid)[0]
    assert (movement["change"], movement["reason"]) == (4, "returned")
    assert "Removed 4 x 100nF from this repair. Returned to stock." in [
        n["body"] for n in items.list_notes(db, item)
    ]


def test_a_part_line_cannot_be_removed_through_another_item(db, uid):
    cid = make_component(db, uid)
    first, second = make_item(db, uid), make_item(db, uid)
    stock.use_part(db, uid, first, cid, 1)
    line = stock.list_parts_used(db, first)[0]
    with pytest.raises(ValueError, match="not on this item"):
        stock.remove_part_line(db, uid, second, line["id"])
    assert len(stock.list_parts_used(db, first)) == 1


# --- the books add up -----------------------------------------------------------------


def test_books_agree_after_a_busy_week(db, uid):
    a = make_component(db, uid, part="A", quantity=20, cost=10)
    b = make_component(db, uid, part="B", quantity=5, cost=300)
    one, two = make_item(db, uid), make_item(db, uid)
    stock.use_part(db, uid, one, a, 4)
    stock.use_part(db, uid, one, b, 2)
    stock.use_part(db, uid, two, a, 6)
    stock.receive(db, uid, a, 30, 12)
    stock.adjust(db, uid, b, 2, "Lost two")
    line = stock.list_parts_used(db, one)[0]
    stock.remove_part_line(db, uid, one, line["id"])
    assert stock.check_consistency(db) == []


def test_check_finds_a_quantity_that_was_edited_by_hand(db, uid):
    cid = make_component(db, uid, quantity=10)
    db.execute("UPDATE components SET quantity = 11 WHERE id = ?", (cid,))
    db.commit()
    (problem,) = stock.check_consistency(db)
    assert "quantity is 11 but its movements add up to 10" in problem


def test_check_finds_a_part_line_that_was_deleted_by_hand(db, uid):
    cid = make_component(db, uid)
    item = make_item(db, uid)
    stock.use_part(db, uid, item, cid, 2)
    db.execute("DELETE FROM parts_used")
    db.commit()
    (problem,) = stock.check_consistency(db)
    assert "stock movements say 2 used but the item lists 0" in problem


def test_low_stock_rule(db, uid):
    make_component(db, uid, part="plenty", quantity=50, minimum=10)
    make_component(db, uid, part="at-level", quantity=10, minimum=10)
    make_component(db, uid, part="below", quantity=3, minimum=10)
    make_component(db, uid, part="no-warning", quantity=0, minimum=0)
    low = [c["part_number"] for c in stock.list_components(db, low_only=True)]
    assert low == ["at-level", "below"]
    assert stock.low_stock_count(db) == 2


# --- profit ---------------------------------------------------------------------------


def sell(db, uid, item, price):
    for current, new in [
        ("acquired", "diagnosing"),
        ("diagnosing", "repaired"),
        ("repaired", "listed"),
    ]:
        items.change_status(db, uid, item, new, expected_from=current)
    items.change_status(
        db, uid, item, "sold", expected_from="listed", sale_pence=price, sold_on="2026-12-10"
    )


def test_profit_for_one_item(db, uid):
    cid = make_component(db, uid, quantity=10, cost=125)
    item = make_item(db, uid, purchase=2000, fees=150)
    stock.use_part(db, uid, item, cid, 2)  # 250p of parts
    sell(db, uid, item, 6000)
    result = profit.summary(db, items.get_item(db, item))
    assert result == {"parts": 250, "total_cost": 2400, "profit": 3600}


def test_an_unsold_item_has_costs_but_no_profit(db, uid):
    item = make_item(db, uid, purchase=2000, fees=100)
    result = profit.summary(db, items.get_item(db, item))
    assert result == {"parts": 0, "total_cost": 2100, "profit": None}


def test_a_loss_is_negative(db, uid):
    item = make_item(db, uid, purchase=5000)
    sell(db, uid, item, 3000)
    assert profit.summary(db, items.get_item(db, item))["profit"] == -2000


def test_totals_match_the_sum_of_each_items_profit(db, uid):
    cid = make_component(db, uid, quantity=100, cost=33)
    sold_ids = []
    for purchase, fees, parts, price in [
        (2000, 100, 3, 6000),
        (500, 0, 0, 400),
        (1200, 50, 7, 5000),
    ]:
        item = make_item(db, uid, purchase=purchase, fees=fees)
        if parts:
            stock.use_part(db, uid, item, cid, parts)
        sell(db, uid, item, price)
        sold_ids.append(item)
    unsold = make_item(db, uid, purchase=9999)  # must not count
    stock.use_part(db, uid, unsold, cid, 5)

    per_item = [profit.summary(db, items.get_item(db, i)) for i in sold_ids]
    totals = profit.totals(db)
    assert totals["sold"] == 3
    assert totals["revenue"] == 6000 + 400 + 5000
    assert totals["profit"] == sum(p["profit"] for p in per_item)
    assert totals["cost"] == sum(p["total_cost"] for p in per_item)


def test_totals_with_nothing_sold(db):
    assert profit.totals(db) == {
        "sold": 0,
        "revenue": 0,
        "cost": 0,
        "scrapped": 0,
        "scrapped_loss": 0,
        "profit": 0,
    }


def scrap(db, uid, item):
    items.change_status(db, uid, item, "diagnosing", expected_from="acquired")
    items.change_status(db, uid, item, "scrapped", expected_from="diagnosing")


def test_a_scrapped_item_counts_as_a_loss_of_what_was_paid_and_the_parts(db, uid):
    comp = make_component(db, uid, quantity=10, cost=125)
    item = make_item(db, uid, purchase=2000, fees=300)
    stock.use_part(db, uid, item, comp, 2)  # 250p of parts
    scrap(db, uid, item)
    totals = profit.totals(db)
    assert totals["scrapped"] == 1
    assert totals["scrapped_loss"] == 2250  # 2000 paid + 250 of parts, and not the 300 of fees
    assert totals["profit"] == -2250


def test_scrapping_counts_against_the_profit_from_sold_items(db, uid):
    sold = make_item(db, uid, purchase=1000)
    sell(db, uid, sold, 5000)  # a profit of 4000
    lost = make_item(db, uid, purchase=1500)
    scrap(db, uid, lost)
    totals = profit.totals(db)
    assert (totals["revenue"], totals["cost"], totals["scrapped_loss"]) == (5000, 1000, 1500)
    assert totals["profit"] == 4000 - 1500


def test_an_item_still_being_repaired_is_not_counted_either_way(db, uid):
    make_item(db, uid, purchase=9999)
    assert profit.totals(db)["profit"] == 0
    assert profit.scrapped_loss(2000, 250) == 2250


def test_two_people_taking_the_last_part_at_once_cannot_both_succeed(app, db, uid):
    # Two separate connections, as two people on two phones would have, racing for one part.
    import threading

    from repair_tracker.db import connect

    cid = make_component(db, uid, quantity=1)
    first, second = make_item(db, uid), make_item(db, uid)
    barrier = threading.Barrier(2)
    outcomes = []

    def take(item_id):
        conn = connect(app.config["DATABASE"])
        try:
            barrier.wait()
            stock.use_part(conn, uid, item_id, cid, 1)
            outcomes.append("ok")
        except ValueError as error:
            outcomes.append(str(error))
        finally:
            conn.close()

    threads = [threading.Thread(target=take, args=(i,)) for i in (first, second)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert sorted(o[:10] for o in outcomes) == ["Not enough", "ok"]
    assert quantity(db, cid) == 0
    assert stock.check_consistency(db) == []
