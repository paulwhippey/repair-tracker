"""An item that is given up on while it waits for parts can be scrapped."""

import re
from datetime import date

import pytest
from conftest import log_in
from test_item_pages import add_item, post
from test_stage_pages import bar_of, page, press, stage_classes, status_choices
from test_stock_pages import add_component

from repair_tracker import history, items, reports, stock


@pytest.fixture
def signed_in(client, user):
    log_in(client)
    return client


def waiting(client, **item):
    found = add_item(client, **item)
    press(client, found, "diagnosing")
    press(client, found, "waiting_for_parts")
    return found


def test_a_waiting_item_can_be_scrapped_and_the_page_says_so(signed_in):
    item = waiting(signed_in)
    press(signed_in, item, "scrapped")
    html = page(signed_in, item)
    assert 'class="badge scrapped"' in html
    assert status_choices(html, item) == [] or "Change status" not in html


def test_the_bar_keeps_the_ticks_it_earned_and_drops_the_hold(signed_in):
    item = waiting(signed_in)
    press(signed_in, item, "scrapped")
    html = page(signed_in, item)
    # Acquired and Diagnosing were reached, so they keep their ticks. The rest are greyed out.
    assert stage_classes(html) == [
        "stopped-done",
        "stopped-done",
        "stopped",
        "stopped",
        "stopped",
        "scrapped-end",
    ]  # fmt: skip  (the last is the red Scrapped marker)
    assert "Scrapped" in bar_of(html)
    assert "Waiting for parts" not in bar_of(html)  # no longer on hold


def test_the_history_records_the_move_and_the_checks_still_pass(signed_in, db):
    item = waiting(signed_in)
    press(signed_in, item, "scrapped")
    moves = [(c["from_status"], c["to_status"]) for c in history.list_changes(db, item)]
    assert moves == [
        (None, "acquired"),
        ("acquired", "diagnosing"),
        ("diagnosing", "waiting_for_parts"),
        ("waiting_for_parts", "scrapped"),
    ]
    assert history.check_consistency(db) == []


def test_it_still_cannot_jump_from_waiting_to_repaired_listed_or_sold(signed_in):
    item = waiting(signed_in)
    assert status_choices(page(signed_in, item), item) == ["diagnosing", "scrapped"]
    token = re.search(r'name="csrf_token" value="([^"]+)"', page(signed_in, item)).group(1)
    for new in ("repaired", "listed", "sold"):
        response = signed_in.post(
            f"/items/{item}/status",
            data={
                "csrf_token": token,
                "from_status": "waiting_for_parts",
                "new_status": new,
                "sale": "10",
                "sold_on": "2026-12-10",
            },
            follow_redirects=True,
        )
        assert "cannot move" in response.get_data(as_text=True), new
    assert 'class="badge waiting_for_parts"' in page(signed_in, item)


def test_a_scrapped_item_is_final_and_its_parts_are_locked(signed_in):
    item = waiting(signed_in)
    press(signed_in, item, "scrapped")
    html = page(signed_in, item)
    assert "Change status" not in html
    assert "Parts cannot be changed on a sold or scrapped item." in html or "Use part" not in html


def test_parts_already_used_count_as_the_scrapped_loss_in_the_reports(signed_in, db):
    part = add_component(signed_in, quantity="10", unit_cost="2.00")
    item = waiting(signed_in, purchase="30")
    post(
        signed_in,
        f"/items/{item}/parts",
        {"component_id": str(part), "quantity": "3"},
        page=f"/items/{item}",
    )
    press(signed_in, item, "scrapped")
    data = reports.build(db, date.today().year, __import__("zoneinfo").ZoneInfo("Europe/London"))
    assert data["totals"]["scrapped"] == 1
    assert data["totals"]["scrapped_loss"] == 3000 + 3 * 200  # what was paid, plus the parts
    assert stock.check_consistency(db) == []


def test_the_item_list_and_search_show_it_as_scrapped(signed_in):
    item = waiting(signed_in, make="Zanussi")
    press(signed_in, item, "scrapped")
    assert "Scrapped" in signed_in.get("/items?status=scrapped").get_data(as_text=True)
    assert items.item_code(item) in signed_in.get("/items?status=scrapped").get_data(as_text=True)
    waiting_page = signed_in.get("/items?status=waiting_for_parts").get_data(as_text=True)
    assert items.item_code(item) not in waiting_page
