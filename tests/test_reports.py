from datetime import date
from zoneinfo import ZoneInfo

import pytest

from repair_tracker import items, profit, reports, stock, users

LONDON = ZoneInfo("Europe/London")


@pytest.fixture
def uid(db):
    return users.create_user(db, "alice", "correct horse battery")


def make_item(db, uid, acquired="2026-03-10", purchase=2000, fees=0, make="Marantz"):
    return items.create_item(
        db,
        uid,
        {
            "make": make,
            "model": "",
            "serial_number": "",
            "fault": "",
            "seal_details": "",
            "purchase_pence": purchase,
            "fees_pence": fees,
            "acquired_on": acquired,
        },
    )


def sell(db, uid, item, price, day):
    for current, new in [
        ("acquired", "diagnosing"),
        ("diagnosing", "repaired"),
        ("repaired", "listed"),
    ]:
        items.change_status(db, uid, item, new, expected_from=current)
    items.change_status(
        db, uid, item, "sold", expected_from="listed", sale_pence=price, sold_on=day
    )


def scrap(db, uid, item, when="2026-05-12T10:00:00Z"):
    items.change_status(db, uid, item, "diagnosing", expected_from="acquired")
    items.change_status(db, uid, item, "scrapped", expected_from="diagnosing")
    db.execute(
        "UPDATE status_changes SET created_at = ? WHERE item_id = ? AND to_status = 'scrapped'",
        (when, item),
    )
    db.commit()


def make_part(db, uid, part="2N3904", quantity=100, cost=10):
    return stock.create_component(
        db,
        uid,
        {"part_number": part, "description": f"{part} part", "package": "", "location": "",
         "min_quantity": 0, "quantity": quantity, "unit_cost_pence": cost},
    )  # fmt: skip


def use(db, uid, item, comp, qty, when):
    stock.use_part(db, uid, item, comp, qty)
    db.execute(
        "UPDATE parts_used SET created_at = ? WHERE id = (SELECT MAX(id) FROM parts_used)", (when,)
    )
    db.commit()


def receive(db, uid, comp, qty, cost, when):
    stock.receive(db, uid, comp, qty, cost)
    db.execute(
        "UPDATE stock_movements SET created_at = ?"
        " WHERE id = (SELECT MAX(id) FROM stock_movements)",
        (when,),
    )
    db.commit()


def build(db, year=2026):
    return reports.build(db, year, LONDON)


def month(data, key):
    return next(m for m in data["months"] if m["key"] == key)


# --- the year and its months ----------------------------------------------------------


def test_a_year_has_twelve_months_in_order(db):
    data = build(db)
    assert [m["key"] for m in data["months"]] == [f"2026-{n:02d}" for n in range(1, 13)]
    assert [m["label"] for m in data["months"]][:3] == ["Jan", "Feb", "Mar"]


def test_an_empty_database_gives_zeros_and_no_errors(db):
    data = build(db)
    for name, value in data["totals"].items():
        assert value in (0, None), name
    assert data["parts_ranking"] == [] and data["parts_unused"] == []
    assert all(m["profit"] == 0 and m["cash"] == 0 for m in data["months"])


@pytest.mark.parametrize(
    ("text", "default", "expected"),
    [
        (None, 2026, 2026),
        ("", 2026, 2026),
        ("2025", 2026, 2025),
        ("2000", 2026, 2000),
        ("2100", 2026, 2100),
    ],
)
def test_parse_year(text, default, expected):
    assert reports.parse_year(text, default) == expected


@pytest.mark.parametrize(
    "text", ["1999", "2101", "26", "20260", "abc", "-2026", "2026.0", " 2026", "2026 "]
)
def test_bad_years_are_refused(text):
    with pytest.raises(ValueError):
        reports.parse_year(text, 2026)


def test_the_years_offered_run_from_the_first_with_data_to_this_year(db, uid):
    assert reports.available_years(db, 2026) == [2026]
    make_item(db, uid, acquired="2024-11-01")
    assert reports.available_years(db, 2026) == [2024, 2025, 2026]
    make_item(db, uid, acquired="2027-02-01")  # a date ahead of today stretches the list
    assert reports.available_years(db, 2026) == [2024, 2025, 2026, 2027]


# --- money in and out -----------------------------------------------------------------


def test_purchases_count_in_the_month_acquired_and_sales_and_fees_in_the_month_sold(db, uid):
    item = make_item(db, uid, acquired="2026-03-10", purchase=2000, fees=350)
    sell(db, uid, item, 9000, "2026-05-02")
    data = build(db)
    march, may = month(data, "2026-03"), month(data, "2026-05")
    assert (march["purchases"], march["sales"], march["fees"]) == (2000, 0, 0)
    assert (may["purchases"], may["sales"], may["fees"]) == (0, 9000, 350)
    assert may["money_out"] == 350 and may["cash"] == 9000 - 350
    assert march["money_out"] == 2000 and march["cash"] == -2000


def test_fees_on_an_item_that_is_not_sold_are_not_counted_yet(db, uid):
    make_item(db, uid, purchase=1000, fees=500)
    assert build(db)["totals"]["fees"] == 0


def test_parts_bought_count_in_the_month_the_stock_was_received_not_used(db, uid):
    comp = make_part(db, uid, quantity=0)
    receive(db, uid, comp, 10, 125, "2026-02-14T12:00:00Z")
    item = make_item(db, uid)
    use(db, uid, item, comp, 4, "2026-07-01T09:00:00Z")
    data = build(db)
    assert month(data, "2026-02")["parts_bought"] == 1250
    assert month(data, "2026-02")["parts_used"] == 0
    assert month(data, "2026-07")["parts_used"] == 4 * 125
    assert month(data, "2026-07")["parts_bought"] == 0


def test_opening_stock_is_not_money_out(db, uid):
    make_part(db, uid, quantity=50, cost=200)  # entered to start the records
    assert build(db)["totals"]["parts_bought"] == 0


def test_a_stock_check_is_not_money_out(db, uid):
    comp = make_part(db, uid, quantity=10)
    stock.adjust(db, uid, comp, 40, "Found a box")
    assert build(db)["totals"]["parts_bought"] == 0


def test_other_years_are_left_out_and_appear_in_their_own_year(db, uid):
    sell(db, uid, make_item(db, uid, acquired="2025-12-30", purchase=1000), 5000, "2026-01-03")
    this_year, last_year = build(db, 2026), build(db, 2025)
    assert this_year["totals"]["sales"] == 5000 and this_year["totals"]["purchases"] == 0
    assert last_year["totals"]["sales"] == 0 and last_year["totals"]["purchases"] == 1000


# --- profit ---------------------------------------------------------------------------


def test_profit_is_the_sale_less_what_was_paid_its_fees_and_the_parts_used(db, uid):
    comp = make_part(db, uid, quantity=20, cost=125)
    item = make_item(db, uid, acquired="2026-03-10", purchase=2000, fees=150)
    use(db, uid, item, comp, 2, "2026-03-20T10:00:00Z")  # 250 of parts
    sell(db, uid, item, 6000, "2026-04-02")
    april = month(build(db), "2026-04")
    assert (april["sold"], april["cost_of_sold"], april["profit"]) == (1, 2400, 3600)


def test_profit_is_counted_in_the_month_of_the_sale_whenever_the_costs_were_incurred(db, uid):
    item = make_item(db, uid, acquired="2026-01-05", purchase=2000)
    sell(db, uid, item, 5000, "2026-09-09")
    data = build(db)
    assert month(data, "2026-01")["profit"] == 0
    assert month(data, "2026-09")["profit"] == 3000


def test_a_scrapped_item_is_a_loss_in_the_month_it_was_scrapped_of_what_was_paid_and_parts(db, uid):
    comp = make_part(db, uid, quantity=20, cost=100)
    item = make_item(db, uid, acquired="2026-03-10", purchase=3000, fees=900)
    use(db, uid, item, comp, 3, "2026-03-12T10:00:00Z")
    scrap(db, uid, item, when="2026-05-12T10:00:00Z")
    data = build(db)
    may = month(data, "2026-05")
    assert (may["scrapped"], may["scrapped_loss"], may["profit"]) == (
        1,
        3300,
        -3300,
    )  # not the fees
    assert month(data, "2026-03")["profit"] == 0


def test_scrapping_just_after_midnight_in_summer_belongs_to_the_next_month_in_uk_time(db, uid):
    item = make_item(db, uid, purchase=1000)
    scrap(db, uid, item, when="2026-06-30T23:30:00Z")  # 00:30 on 1 July in London
    data = build(db)
    assert month(data, "2026-06")["scrapped"] == 0 and month(data, "2026-07")["scrapped"] == 1


def test_a_scrapped_item_with_no_history_uses_the_time_it_was_last_changed(db, uid):
    item = make_item(db, uid, purchase=1000)
    scrap(db, uid, item)
    db.execute("DELETE FROM status_changes WHERE item_id = ? AND to_status = 'scrapped'", (item,))
    db.execute("UPDATE items SET updated_at = '2026-08-20T10:00:00Z' WHERE id = ?", (item,))
    db.commit()
    assert month(build(db), "2026-08")["scrapped_loss"] == 1000


def test_profit_for_a_month_is_sales_less_costs_of_what_sold_less_scrapped_losses(db, uid):
    sold = make_item(db, uid, acquired="2026-02-01", purchase=1000, fees=100)
    sell(db, uid, sold, 4000, "2026-06-10")
    lost = make_item(db, uid, acquired="2026-02-02", purchase=700)
    scrap(db, uid, lost, when="2026-06-15T10:00:00Z")
    june = month(build(db), "2026-06")
    assert (
        june["profit"]
        == 4000 - 1100 - 700
        == june["sales"] - june["cost_of_sold"] - june["scrapped_loss"]
    )


# --- the figures agree with each other ------------------------------------------------


def busy_database(db, uid):
    comp = make_part(db, uid, quantity=500, cost=37)
    for index, (acquired, purchase, fees, price, sold_on, parts) in enumerate(
        [
            ("2025-11-03", 1500, 120, 5200, "2025-12-20", 4),
            ("2025-12-28", 800, 0, 1900, "2026-01-02", 0),
            ("2026-02-10", 2500, 300, 8800, "2026-04-04", 7),
            ("2026-03-01", 4000, 0, 3100, "2026-04-30", 2),
            ("2026-05-17", 600, 50, 2400, "2026-12-31", 1),
        ]
    ):
        item = make_item(db, uid, acquired=acquired, purchase=purchase, fees=fees, make=f"m{index}")
        if parts:
            use(db, uid, item, comp, parts, f"{acquired}T10:00:00Z")
        sell(db, uid, item, price, sold_on)
    for acquired, purchase, parts, when in [
        ("2025-10-01", 900, 3, "2025-11-15T10:00:00Z"),
        ("2026-06-01", 1300, 0, "2026-08-08T10:00:00Z"),
    ]:
        item = make_item(db, uid, acquired=acquired, purchase=purchase, make="scrap")
        if parts:
            use(db, uid, item, comp, parts, f"{acquired}T10:00:00Z")
        scrap(db, uid, item, when=when)
    make_item(db, uid, acquired="2026-07-01", purchase=777)  # still being repaired


def test_monthly_profit_across_every_year_adds_up_to_the_profit_total(db, uid):
    busy_database(db, uid)
    yearly = sum(build(db, year)["totals"]["profit"] for year in (2025, 2026))
    assert yearly == profit.totals(db)["profit"]


def test_sales_and_scrapped_losses_across_years_match_the_totals_too(db, uid):
    busy_database(db, uid)
    total = profit.totals(db)
    assert sum(build(db, y)["totals"]["sales"] for y in (2025, 2026)) == total["revenue"]
    assert (
        sum(build(db, y)["totals"]["scrapped_loss"] for y in (2025, 2026)) == total["scrapped_loss"]
    )
    assert sum(build(db, y)["totals"]["cost_of_sold"] for y in (2025, 2026)) == total["cost"]


def test_each_sold_items_contribution_equals_the_profit_on_its_own_page(db, uid):
    busy_database(db, uid)
    per_item = sum(
        profit.summary(db, items.get_item(db, row["id"]))["profit"]
        for row in db.execute("SELECT id FROM items WHERE status = 'sold'")
    )
    sold_only = sum(
        build(db, y)["totals"]["sales"] - build(db, y)["totals"]["cost_of_sold"]
        for y in (2025, 2026)
    )
    assert per_item == sold_only


def test_the_cash_view_and_the_profit_view_differ_only_by_timing(db, uid):
    # Over all time, with no stock left over and nothing still being repaired, what came in less
    # what went out is the profit, except that parts bought but not used are money out and not cost.
    comp = make_part(db, uid, quantity=0)
    receive(db, uid, comp, 10, 100, "2026-01-05T10:00:00Z")  # 1000 of parts bought
    item = make_item(db, uid, acquired="2026-01-06", purchase=2000)
    use(db, uid, item, comp, 4, "2026-01-07T10:00:00Z")  # 400 of them used
    sell(db, uid, item, 7000, "2026-02-01")
    data = build(db)
    totals = data["totals"]
    assert totals["cash"] == 7000 - 2000 - 1000
    assert totals["profit"] == 7000 - 2000 - 400
    assert totals["profit"] - totals["cash"] == 1000 - 400  # the parts still on the shelf


# --- time zones and boundaries --------------------------------------------------------


@pytest.mark.parametrize(
    ("stamp", "expected_month"),
    [
        ("2026-06-30T22:59:59Z", "2026-06"),
        ("2026-06-30T23:00:00Z", "2026-07"),  # midnight in London in summer
        ("2026-12-31T23:59:59Z", "2026-12"),  # in winter London is the same as UTC
        ("2026-01-31T23:59:59Z", "2026-01"),
        ("2026-03-31T23:30:00Z", "2026-04"),  # summer time has begun
    ],
)
def test_a_time_is_put_in_the_month_it_was_in_the_uk(db, uid, stamp, expected_month):
    comp = make_part(db, uid, quantity=10, cost=100)
    use(db, uid, make_item(db, uid), comp, 1, stamp)
    assert month(build(db), expected_month)["parts_used"] == 100
    assert build(db)["totals"]["parts_used"] == 100


def test_something_just_after_new_year_in_uk_time_belongs_to_the_new_year(db, uid):
    comp = make_part(db, uid, quantity=10, cost=100)
    use(db, uid, make_item(db, uid), comp, 1, "2026-12-31T23:59:59Z")
    receive(db, uid, comp, 5, 100, "2027-01-01T00:00:01Z")
    assert build(db, 2026)["totals"]["parts_used"] == 100
    assert build(db, 2026)["totals"]["parts_bought"] == 0
    assert build(db, 2027)["totals"]["parts_bought"] == 500


# --- parts ----------------------------------------------------------------------------


def test_parts_are_ranked_by_how_often_they_are_used_then_quantity_then_name(db, uid):
    a, b, c = (
        make_part(db, uid, "B-part"),
        make_part(db, uid, "A-part"),
        make_part(db, uid, "C-part"),
    )
    one, two, three = (make_item(db, uid) for _ in range(3))
    for item in (one, two, three):
        use(db, uid, item, a, 1, "2026-04-01T10:00:00Z")  # used 3 times
    use(db, uid, one, b, 5, "2026-04-02T10:00:00Z")  # used twice, in total 7
    use(db, uid, two, b, 2, "2026-04-03T10:00:00Z")
    use(db, uid, one, c, 1, "2026-04-04T10:00:00Z")  # used twice, in total 2
    use(db, uid, two, c, 1, "2026-04-05T10:00:00Z")
    ranking = build(db)["parts_ranking"]
    assert [(r["part_number"], r["uses"], r["quantity"]) for r in ranking] == [
        ("B-part", 3, 3),
        ("A-part", 2, 7),
        ("C-part", 2, 2),
    ]


def test_equal_uses_and_quantities_are_ordered_by_name_ignoring_case(db, uid):
    zed, alpha, beta = (
        make_part(db, uid, "zed"),
        make_part(db, uid, "Alpha"),
        make_part(db, uid, "beta"),
    )
    item = make_item(db, uid)
    for comp in (zed, alpha, beta):
        use(db, uid, item, comp, 1, "2026-04-01T10:00:00Z")
    assert [r["part_number"] for r in build(db)["parts_ranking"]] == ["Alpha", "beta", "zed"]


def test_ranking_sorts_by_uses_first(db, uid):
    often, rarely = make_part(db, uid, "often"), make_part(db, uid, "rarely")
    one, two = make_item(db, uid), make_item(db, uid)
    use(db, uid, one, rarely, 50, "2026-04-01T10:00:00Z")  # lots in one go
    use(db, uid, one, often, 1, "2026-04-01T11:00:00Z")
    use(db, uid, two, often, 1, "2026-04-02T11:00:00Z")
    ranking = build(db)["parts_ranking"]
    assert [(r["part_number"], r["uses"], r["quantity"]) for r in ranking] == [
        ("often", 2, 2),
        ("rarely", 1, 50),
    ]


def test_ranking_uses_only_this_years_uses_and_lists_the_rest_as_not_used(db, uid):
    used_now = make_part(db, uid, "now")
    used_before = make_part(db, uid, "before")
    make_part(db, uid, "never", quantity=7, cost=40)
    item = make_item(db, uid)
    use(db, uid, item, used_now, 2, "2026-05-01T10:00:00Z")
    use(db, uid, item, used_before, 1, "2025-05-01T10:00:00Z")
    data = build(db)
    assert [r["part_number"] for r in data["parts_ranking"]] == ["now"]
    assert [u["part_number"] for u in data["parts_unused"]] == ["before", "never"]
    assert data["parts_unused"][1]["in_stock"] == 7
    assert data["parts_unused"][1]["stock_value"] == 7 * 40
    assert build(db, 2025)["parts_ranking"][0]["part_number"] == "before"


def test_a_part_taken_off_a_repair_is_no_longer_counted_as_used(db, uid):
    comp = make_part(db, uid, cost=100)
    item = make_item(db, uid)
    use(db, uid, item, comp, 3, "2026-05-01T10:00:00Z")
    line = stock.list_parts_used(db, item)[0]
    stock.remove_part_line(db, uid, item, line["id"])
    data = build(db)
    assert data["totals"]["parts_used"] == 0 and data["parts_ranking"] == []


def test_parts_used_by_month_adds_up_to_the_ranking_cost(db, uid):
    comp = make_part(db, uid, cost=37)
    for index, when in enumerate(
        ["2026-01-05T10:00:00Z", "2026-03-05T10:00:00Z", "2026-03-06T10:00:00Z"], 1
    ):
        use(db, uid, make_item(db, uid), comp, index, when)
    data = build(db)
    assert data["totals"]["parts_used"] == sum(r["cost"] for r in data["parts_ranking"]) == 37 * 6


# --- repairs --------------------------------------------------------------------------


def set_history(db, item, to_status, when):
    db.execute(
        "UPDATE status_changes SET created_at = ? WHERE item_id = ? AND to_status = ?",
        (when, item, to_status),
    )
    db.commit()


def test_items_acquired_repaired_and_sold_are_counted_in_their_own_months(db, uid):
    one = make_item(db, uid, acquired="2026-02-10")
    two = make_item(db, uid, acquired="2026-02-20")
    make_item(db, uid, acquired="2026-03-01")
    sell(db, uid, one, 5000, "2026-04-01")
    set_history(db, one, "repaired", "2026-03-05T10:00:00Z")
    items.change_status(db, uid, two, "diagnosing", expected_from="acquired")
    items.change_status(db, uid, two, "repaired", expected_from="diagnosing")
    set_history(db, two, "repaired", "2026-03-25T10:00:00Z")
    data = build(db)
    assert month(data, "2026-02")["acquired"] == 2 and month(data, "2026-03")["acquired"] == 1
    assert month(data, "2026-03")["repaired"] == 2
    assert month(data, "2026-04")["sold"] == 1


def test_average_days_to_repair_and_to_sell(db, uid):
    one = make_item(db, uid, acquired="2026-03-01")
    two = make_item(db, uid, acquired="2026-03-01")
    for item, repaired, sold, price in (
        (one, "2026-03-11T10:00:00Z", "2026-04-10", 5000),
        (two, "2026-03-21T10:00:00Z", "2026-04-20", 5000),
    ):
        sell(db, uid, item, price, sold)
        set_history(db, item, "repaired", repaired)
    data = build(db)
    assert month(data, "2026-03")["days_to_repair"] == 15.0  # 10 and 20 days
    assert month(data, "2026-04")["days_to_sell"] == 45.0  # 40 and 50 days
    assert data["totals"]["days_to_repair"] == 15.0 and data["totals"]["days_to_sell"] == 45.0


def test_months_with_nothing_repaired_or_sold_have_no_average_not_zero(db, uid):
    data = build(db)
    assert month(data, "2026-01")["days_to_repair"] is None
    assert month(data, "2026-01")["days_to_sell"] is None


def test_days_are_never_negative_when_the_dates_were_typed_the_wrong_way_round(db, uid):
    item = make_item(db, uid, acquired="2026-06-20")
    sell(db, uid, item, 1000, "2026-06-25")
    # The app will not accept a sale before the acquisition, so a bad date has to come from an
    # edit to the database. It must still not give a negative number of days.
    db.execute("UPDATE items SET sold_on = '2026-06-10' WHERE id = ?", (item,))
    set_history(db, item, "repaired", "2026-06-05T10:00:00Z")
    assert month(build(db), "2026-06")["days_to_sell"] == 0.0
    assert month(build(db), "2026-06")["days_to_repair"] == 0.0


def test_an_item_repaired_in_one_year_and_sold_in_the_next_counts_in_each(db, uid):
    item = make_item(db, uid, acquired="2025-12-01")
    sell(db, uid, item, 5000, "2026-01-15")
    set_history(db, item, "repaired", "2025-12-20T10:00:00Z")
    assert build(db, 2025)["totals"]["repaired"] == 1 and build(db, 2025)["totals"]["sold"] == 0
    assert build(db, 2026)["totals"]["repaired"] == 0 and build(db, 2026)["totals"]["sold"] == 1


def test_the_overview_has_counts_totals_and_low_stock(db, uid):
    make_item(db, uid)
    comp = make_part(db, uid, quantity=1)
    db.execute("UPDATE components SET min_quantity = 5 WHERE id = ?", (comp,))
    db.commit()
    view = reports.overview(db)
    assert view["counts"]["acquired"] == 1 and view["low_stock"] == 1
    assert view["totals"]["profit"] == 0 and "acquired" in view["statuses"]


def test_a_year_total_equals_the_sum_of_its_months(db, uid):
    busy_database(db, uid)
    data = build(db)
    for name in (
        "sales",
        "purchases",
        "fees",
        "parts_bought",
        "money_out",
        "cash",
        "profit",
        "sold",
        "scrapped_loss",
    ):
        assert data["totals"][name] == sum(m[name] for m in data["months"]), name
    assert date(2026, 1, 1).year == data["year"]
