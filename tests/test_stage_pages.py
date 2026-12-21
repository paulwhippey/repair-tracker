import html as htmllib
import re
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from conftest import log_in
from test_item_pages import add_item, post, status_choices, status_form, status_options

from repair_tracker import history
from repair_tracker.db import connect


@pytest.fixture
def signed_in(client, user):
    log_in(client)
    return client


def page(client, item):
    return client.get(f"/items/{item}").get_data(as_text=True)


def bar_of(html):
    return re.search(r'<section class="process".*?</section>', html, re.S).group(0)


def stage_classes(html):
    """The state of each stage as drawn, left to right, such as ['done', 'current', 'todo']."""
    return re.findall(r'<li class="stage ([\w-]+)"', bar_of(html))


def press(client, item, new_status, **extra):
    """Change an item's status the way a person does: choose it in the drop-down and submit.

    It uses only what the page supplies, and refuses to choose a status that the drop-down
    does not offer, so every use of it also checks that the choice was really there.
    """
    html = page(client, item)
    form = status_form(html, item)
    assert form is not None, "the page has no status drop-down"
    choices = status_choices(html, item)
    assert new_status in choices, f"{new_status} is not offered. The drop-down has {choices}"
    fields = dict(re.findall(r'<input type="hidden" name="(\w+)" value="([^"]*)"', form))
    fields.update({"new_status": new_status, **extra})
    return client.post(
        re.search(r'action="([^"]+)"', form).group(1), data=fields, follow_redirects=True
    )


def to_listed(client, item):
    for new in ("diagnosing", "repaired", "listed"):
        press(client, item, new)


# --- the bar is for looking at --------------------------------------------------------


def test_the_bar_has_nothing_to_click(signed_in):
    item = add_item(signed_in)
    for new in ("diagnosing", "waiting_for_parts", "diagnosing", "repaired", "listed"):
        press(signed_in, item, new)
        bar = bar_of(page(signed_in, item))
        for tag in ("<form", "<button", "<a ", "<a>", "<input", "<select", "<details", "<script"):
            assert tag not in bar, f"{tag} found in the bar when moving to {new}"
    press(signed_in, item, "sold", sale="50", sold_on="2026-12-10")
    assert "<form" not in bar_of(page(signed_in, item))


def test_a_scrapped_bar_has_nothing_to_click_either(signed_in):
    item = add_item(signed_in)
    press(signed_in, item, "diagnosing")
    press(signed_in, item, "scrapped")
    bar = bar_of(page(signed_in, item))
    assert "<form" not in bar and "<button" not in bar and "<a " not in bar


def test_the_drop_down_is_back_outside_the_bar(signed_in):
    item = add_item(signed_in)
    html = page(signed_in, item)
    assert '<select name="new_status">' in html
    assert '<select name="new_status">' not in bar_of(html)
    assert "Change status" in html
    # It comes straight after the bar, so the two are seen together.
    assert html.index("</section>") < html.index('<select name="new_status">') < html.index("<dl")


def test_the_bar_is_on_the_item_page_with_five_stages_in_order(signed_in):
    item = add_item(signed_in)
    html = page(signed_in, item)
    items = re.findall(r'<li class="stage [\w-]+"[^>]*>.*?</li>', bar_of(html), re.S)
    names = [re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", li)).strip() for li in items]
    for position, expected in enumerate(("Acquired", "Diagnosing", "Repaired", "Listed", "Sold")):
        assert expected in names[position], names
    assert "Waiting for parts" not in bar_of(html)  # it is a hold, not a stage


def test_the_bar_follows_an_item_through_its_life(signed_in):
    item = add_item(signed_in)
    expected = [
        ("diagnosing", ["done", "current", "todo", "todo", "todo"]),
        ("repaired", ["done", "done", "current", "todo", "todo"]),
        ("listed", ["done", "done", "done", "current", "todo"]),
    ]
    assert stage_classes(page(signed_in, item)) == ["current", "todo", "todo", "todo", "todo"]
    for new, classes in expected:
        press(signed_in, item, new)
        assert stage_classes(page(signed_in, item)) == classes
    press(signed_in, item, "sold", sale="50", sold_on="2026-12-10")
    assert stage_classes(page(signed_in, item)) == ["done"] * 5


def test_each_stage_is_marked_for_people_who_cannot_see_colour(signed_in):
    item = add_item(signed_in)
    press(signed_in, item, "diagnosing")
    bar = bar_of(page(signed_in, item))
    assert bar.count('aria-current="step"') == 1  # only the current stage
    assert "&#10003;" in bar  # a tick on the finished one
    assert "completed" in bar and "current stage" in bar and "not reached yet" in bar
    assert 'aria-label="Where this item is in the repair"' in bar


def test_each_stage_shows_when_it_was_entered_and_how_long_the_item_has_been_there(signed_in):
    item = add_item(signed_in)
    press(signed_in, item, "diagnosing")
    bar = bar_of(page(signed_in, item))
    today = datetime.now(ZoneInfo("Europe/London")).date()
    assert bar.count(f"{today.day} {today:%b %Y}") == 2  # acquired today, diagnosing today
    assert "here for today" in bar


def test_the_page_uses_the_wider_layout(client):
    css = client.get("/static/style.css").get_data(as_text=True)
    assert "max-width: 88rem" in css and "max-width: 40rem" not in css


# --- the drop-down changes the status -------------------------------------------------


def test_moves_available_follow_the_flow_at_every_step(signed_in):
    item = add_item(signed_in)
    assert status_choices(page(signed_in, item), item) == ["diagnosing"]
    press(signed_in, item, "diagnosing")
    assert status_choices(page(signed_in, item), item) == [
        "waiting_for_parts",
        "repaired",
        "scrapped",
    ]
    press(signed_in, item, "repaired")
    assert status_choices(page(signed_in, item), item) == ["listed"]
    press(signed_in, item, "listed")
    assert status_choices(page(signed_in, item), item) == ["sold"]


def test_the_current_status_is_the_one_selected(signed_in):
    item = add_item(signed_in)
    press(signed_in, item, "diagnosing")
    options = status_options(page(signed_in, item), item)
    assert options[0] == ("diagnosing", " selected")
    assert [value for value, selected in options if selected] == ["diagnosing"]


# --- hold and resume ------------------------------------------------------------------


def test_waiting_for_parts_turns_the_diagnosing_stage_amber_and_offers_a_way_back_or_scrap(
    signed_in,
):
    item = add_item(signed_in)
    press(signed_in, item, "diagnosing")
    press(signed_in, item, "waiting_for_parts")
    html = page(signed_in, item)
    assert stage_classes(html) == ["done", "hold", "todo", "todo", "todo"]
    assert "Waiting for parts" in bar_of(html)
    # Back to diagnosing, or give up on it. It cannot jump ahead to repaired.
    assert status_choices(html, item) == ["diagnosing", "scrapped"]
    assert "Scrapped is final" in html


def test_resuming_returns_the_item_to_diagnosing_and_keeps_its_first_date(signed_in, app):
    item = add_item(signed_in)
    press(signed_in, item, "diagnosing")
    press(signed_in, item, "waiting_for_parts")
    press(signed_in, item, "diagnosing")
    assert stage_classes(page(signed_in, item)) == ["done", "current", "todo", "todo", "todo"]
    conn = connect(app.config["DATABASE"])
    path = [(c["from_status"], c["to_status"]) for c in history.list_changes(conn, item)]
    conn.close()
    assert path == [
        (None, "acquired"),
        ("acquired", "diagnosing"),
        ("diagnosing", "waiting_for_parts"),
        ("waiting_for_parts", "diagnosing"),
    ]


# --- selling --------------------------------------------------------------------------


def test_selling_through_the_drop_down_records_the_sale_and_the_profit(signed_in):
    item = add_item(signed_in, purchase="20")
    to_listed(signed_in, item)
    press(signed_in, item, "sold", sale="75", sold_on="2026-12-10")
    html = page(signed_in, item)
    assert "£75.00 on 2026-12-10" in html and "£55.00" in html
    assert status_form(html, item) is None  # nothing more to change


def test_selling_without_a_price_is_refused_and_the_item_stays_listed(signed_in):
    item = add_item(signed_in)
    to_listed(signed_in, item)
    response = press(signed_in, item, "sold", sale="", sold_on="2026-12-10")
    assert "Enter an amount in pounds" in response.get_data(as_text=True)
    assert stage_classes(page(signed_in, item)) == ["done", "done", "done", "current", "todo"]


# --- scrapping ------------------------------------------------------------------------


def test_scrapping_through_the_drop_down_greys_the_bar(signed_in):
    item = add_item(signed_in)
    press(signed_in, item, "diagnosing")
    press(signed_in, item, "scrapped")
    html = page(signed_in, item)
    assert stage_classes(html) == [
        "stopped-done",
        "stopped-done",
        "stopped",
        "stopped",
        "stopped",
        "scrapped-end",
    ]
    assert 'class="stages stopped"' in html
    assert "Scrapped" in bar_of(html)
    assert status_form(html, item) is None  # scrapped is final


def test_scrapping_is_only_offered_while_diagnosing(signed_in):
    item = add_item(signed_in)
    assert "scrapped" not in status_choices(page(signed_in, item), item)
    press(signed_in, item, "diagnosing")
    assert "scrapped" in status_choices(page(signed_in, item), item)
    press(signed_in, item, "repaired")
    assert "scrapped" not in status_choices(page(signed_in, item), item)


def test_a_forged_scrap_from_the_wrong_stage_is_refused_by_the_rules_not_just_hidden(signed_in):
    item = add_item(signed_in)
    to_listed(signed_in, item)
    response = post(
        signed_in,
        f"/items/{item}/status",
        {"from_status": "listed", "new_status": "scrapped"},
        page=f"/items/{item}",
        follow_redirects=True,
    )
    assert "cannot move from Listed to Scrapped" in response.get_data(as_text=True)
    assert stage_classes(page(signed_in, item))[3] == "current"


# --- a stale page and the history -----------------------------------------------------


def test_a_choice_from_an_out_of_date_page_is_refused(signed_in, app):
    item = add_item(signed_in)
    old_form = status_form(page(signed_in, item), item)  # the form as it was when acquired
    press(signed_in, item, "diagnosing")  # someone moves it on
    fields = dict(re.findall(r'<input type="hidden" name="(\w+)" value="([^"]*)"', old_form))
    fields["new_status"] = "diagnosing"
    # Use today's CSRF token, but the old page's idea of the current status.
    fresh = status_form(page(signed_in, item), item)
    fields["csrf_token"] = re.search(r'name="csrf_token" value="([^"]+)"', fresh).group(1)
    response = signed_in.post(f"/items/{item}/status", data=fields, follow_redirects=True)
    assert "Someone else has changed this item" in htmllib.unescape(response.get_data(as_text=True))
    conn = connect(app.config["DATABASE"])
    assert len(history.list_changes(conn, item)) == 2  # not three
    conn.close()


def test_changing_status_writes_one_history_row_by_the_signed_in_user(signed_in, app):
    item = add_item(signed_in)
    press(signed_in, item, "diagnosing")
    conn = connect(app.config["DATABASE"])
    rows = history.list_changes(conn, item)
    assert [(r["from_status"], r["to_status"], r["username"]) for r in rows] == [
        (None, "acquired", "alice"),
        ("acquired", "diagnosing", "alice"),
    ]
    assert history.check_consistency(conn) == []
    conn.close()


def test_the_drop_down_form_carries_a_csrf_token_and_the_status_it_was_drawn_for(signed_in):
    item = add_item(signed_in)
    press(signed_in, item, "diagnosing")
    form = status_form(page(signed_in, item), item)
    assert 'name="csrf_token"' in form
    assert 'name="from_status" value="diagnosing"' in form
    assert 'method="post"' in form


def test_the_bar_does_not_appear_on_other_pages(signed_in):
    add_item(signed_in)
    assert "process" not in signed_in.get("/items").get_data(as_text=True)
