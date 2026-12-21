"""The Status history panel on the item page: every move, who made it and when."""

import re

import pytest
from conftest import PASSWORD, get_csrf_token, log_in
from test_item_pages import add_item
from test_stage_pages import page, press, to_listed

from repair_tracker import users


@pytest.fixture
def signed_in(client, user):
    log_in(client)
    return client


def panel(html):
    return html.split("<h2>Status history</h2>", 1)[1].split("</section>", 1)[0]


def rows(html):
    """Each row of the panel as (when, change, who)."""
    found = []
    for row in re.findall(r"<tr>(.*?)</tr>", panel(html), re.S)[1:]:
        cells = re.findall(r"<td>(.*?)</td>", row, re.S)
        found.append(tuple(cell.strip() for cell in cells))
    return found


def test_a_new_item_has_one_row_saying_who_added_it(signed_in):
    item = add_item(signed_in)
    [(when, change, who)] = rows(page(signed_in, item))
    assert change == "Added as Acquired" and who == "alice"
    assert re.fullmatch(r"\d\d \w{3} \d{4}, \d\d:\d\d", when)


def test_every_move_is_listed_oldest_first_with_both_ends_named(signed_in):
    item = add_item(signed_in)
    for new in ("diagnosing", "waiting_for_parts", "diagnosing", "repaired", "listed"):
        press(signed_in, item, new)
    press(signed_in, item, "sold", sale="90", sold_on="2026-12-10")
    assert [change for _, change, _ in rows(page(signed_in, item))] == [
        "Added as Acquired",
        "Acquired to Diagnosing",
        "Diagnosing to Waiting for parts",
        "Waiting for parts to Diagnosing",
        "Diagnosing to Repaired",
        "Repaired to Listed",
        "Listed to Sold",
    ]


def test_a_scrapped_item_shows_how_it_ended(signed_in):
    item = add_item(signed_in)
    press(signed_in, item, "diagnosing")
    press(signed_in, item, "waiting_for_parts")
    press(signed_in, item, "scrapped")
    assert rows(page(signed_in, item))[-1][1] == "Waiting for parts to Scrapped"


def test_each_row_names_the_person_who_made_the_move(app, db, signed_in):
    users.create_user(db, "bob", PASSWORD)
    item = add_item(signed_in)
    press(signed_in, item, "diagnosing")
    other = app.test_client()
    log_in(other, "bob")
    press(other, item, "repaired")
    assert [who for _, _, who in rows(page(signed_in, item))] == ["alice", "alice", "bob"]


def test_a_row_worked_out_after_the_fact_has_no_person(signed_in, db):
    item = add_item(signed_in)
    db.execute(
        "INSERT INTO status_changes (item_id, from_status, to_status, user_id)"
        " VALUES (?, 'acquired', 'diagnosing', NULL)",
        (item,),
    )
    db.execute("UPDATE items SET status = 'diagnosing' WHERE id = ?", (item,))
    db.commit()
    assert rows(page(signed_in, item))[-1] == (
        rows(page(signed_in, item))[-1][0],
        "Acquired to Diagnosing",
        "-",
    )


@pytest.mark.parametrize(
    ("stored", "shown"),
    [
        ("2026-07-01T23:30:00Z", "02 Jul 2026, 00:30"),
        ("2026-12-01T09:05:00Z", "01 Dec 2026, 09:05"),
    ],
)
def test_times_are_shown_in_uk_time(signed_in, db, stored, shown):
    item = add_item(signed_in)
    db.execute("UPDATE status_changes SET created_at = ? WHERE item_id = ?", (stored, item))
    db.commit()
    assert rows(page(signed_in, item))[0][0] == shown


def test_the_panel_sits_between_parts_used_and_the_repair_log_at_full_width(signed_in):
    html = page(signed_in, add_item(signed_in))
    assert html.index("<h2>Parts used</h2>") < html.index("<h2>Status history</h2>")
    assert html.index("<h2>Status history</h2>") < html.index("<h2>Repair log</h2>")
    before = html.split("<h2>Status history</h2>")[0]
    assert before.rsplit("<section", 1)[1].startswith(' class="panel wide"')


def test_the_panel_is_there_for_an_item_that_was_sold(signed_in):
    item = add_item(signed_in)
    to_listed(signed_in, item)
    press(signed_in, item, "sold", sale="50", sold_on="2026-12-10")
    assert len(rows(page(signed_in, item))) == 5


def test_the_history_page_does_not_change_anything(signed_in, db):
    item = add_item(signed_in)
    before = db.execute("SELECT COUNT(*) FROM status_changes").fetchone()[0]
    for _ in range(3):
        page(signed_in, item)
    assert db.execute("SELECT COUNT(*) FROM status_changes").fetchone()[0] == before
    assert get_csrf_token(signed_in, f"/items/{item}")
