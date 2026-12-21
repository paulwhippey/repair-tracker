"""Filtering the Items list by make and by the date acquired, and showing it a page at a time."""

import re

import pytest
from conftest import log_in
from test_item_pages import add_item
from test_stage_pages import press

from repair_tracker import listing


@pytest.fixture
def signed_in(client, user):
    log_in(client)
    return client


def make_items(client):
    add_item(client, make="Sony", model="a", acquired_on="2026-11-01")
    add_item(client, make="Marantz", model="b", acquired_on="2026-11-15")
    add_item(client, make="sony", model="c", acquired_on="2026-12-01")
    add_item(client, make="Technics", model="d", acquired_on="2026-12-15")


def rows_of(client, url):
    html = client.get(url).get_data(as_text=True)
    return re.findall(r"<td><a href=\"/items/\d+\">(R-\d+)</a></td>", html)


def get(client, **args):
    return client.get("/items", query_string=args)


# --- make -----------------------------------------------------------------------------


def test_the_make_drop_down_lists_each_make_once_whatever_its_capitals(signed_in):
    make_items(signed_in)
    html = get(signed_in).get_data(as_text=True)
    options = re.findall(r'<option value="([^"]*)"', html)
    assert options == ["", "Marantz", "Sony", "Technics"]


def test_a_make_filter_keeps_only_that_make_ignoring_capitals(signed_in):
    make_items(signed_in)
    assert rows_of(signed_in, "/items?make=Sony&sort=code&dir=asc") == ["R-0001", "R-0003"]
    assert rows_of(signed_in, "/items?make=SONY&sort=code&dir=asc") == ["R-0001", "R-0003"]
    assert rows_of(signed_in, "/items?make=marantz") == ["R-0002"]


def test_a_make_with_accents_matches_without_them(signed_in):
    add_item(signed_in, make="Cr\u00e8me", model="x")
    assert rows_of(signed_in, "/items?make=creme") == ["R-0001"]


def test_an_unknown_make_shows_nothing_and_says_so(signed_in):
    make_items(signed_in)
    html = get(signed_in, make="Nobody").get_data(as_text=True)
    assert "No items match." in html and rows_of(signed_in, "/items?make=Nobody") == []


def test_part_of_a_make_does_not_match(signed_in):
    make_items(signed_in)
    assert rows_of(signed_in, "/items?make=Son") == []


def test_the_chosen_make_is_selected_in_the_drop_down(signed_in):
    make_items(signed_in)
    html = get(signed_in, make="sony").get_data(as_text=True)
    assert re.search(r'<option value="Sony" selected>', html)


# --- dates ----------------------------------------------------------------------------


def test_a_date_range_keeps_both_ends(signed_in):
    make_items(signed_in)
    both = rows_of(signed_in, "/items?from=2026-11-15&to=2026-12-01&sort=code&dir=asc")
    assert both == ["R-0002", "R-0003"]


def test_from_alone_and_to_alone(signed_in):
    make_items(signed_in)
    assert rows_of(signed_in, "/items?from=2026-12-01&sort=code&dir=asc") == ["R-0003", "R-0004"]
    assert rows_of(signed_in, "/items?to=2026-11-15&sort=code&dir=asc") == ["R-0001", "R-0002"]


def test_a_single_day_range(signed_in):
    make_items(signed_in)
    assert rows_of(signed_in, "/items?from=2026-11-15&to=2026-11-15") == ["R-0002"]


def test_make_and_dates_and_status_work_together(signed_in):
    make_items(signed_in)
    press(signed_in, 3, "diagnosing")
    assert rows_of(signed_in, "/items?make=sony&from=2026-11-20") == ["R-0003"]
    assert rows_of(signed_in, "/items?make=sony&status=diagnosing") == ["R-0003"]
    assert rows_of(signed_in, "/items?make=sony&status=acquired") == ["R-0001"]
    assert rows_of(signed_in, "/items?make=marantz&from=2026-12-01") == []


def test_a_from_date_after_the_to_date_says_so_and_shows_nothing(signed_in):
    make_items(signed_in)
    response = get(signed_in, **{"from": "2026-12-15", "to": "2026-11-01"})
    html = response.get_data(as_text=True)
    assert response.status_code == 200
    assert "The From date is after the To date" in html and "<tbody>" not in html


@pytest.mark.parametrize("bad", ["yesterday", "2026-13-01", "2026-02-30", "01/12/2026", "x" * 40])
@pytest.mark.parametrize("name", ["from", "to"])
def test_a_date_that_is_not_a_date_is_a_400(signed_in, name, bad):
    assert get(signed_in, **{name: bad}).status_code == 400


def test_blank_filters_mean_no_filter(signed_in):
    make_items(signed_in)
    assert len(rows_of(signed_in, "/items?make=&from=&to=")) == 4
    assert len(rows_of(signed_in, "/items?make=%20%20")) == 4


# --- the form and its links -----------------------------------------------------------


def test_the_filter_form_is_a_get_form_with_the_values_filled_in(signed_in):
    make_items(signed_in)
    html = get(signed_in, make="Sony", **{"from": "2026-11-01", "to": "2026-12-31"}).get_data(
        as_text=True
    )
    form = html.split('<form class="inline item-filter"', 1)[1].split("</form>", 1)[0]
    assert 'method="get"' in html.split("item-filter", 1)[1][:200]
    assert 'name="from" value="2026-11-01"' in form and 'name="to" value="2026-12-31"' in form
    assert "Clear the filter" in form
    assert 'name="csrf_token"' not in form  # reading the list changes nothing


def test_applying_the_filter_keeps_the_status_and_the_sort(signed_in):
    make_items(signed_in)
    html = get(signed_in, status="acquired", sort="model", dir="desc").get_data(as_text=True)
    form = html.split('<form class="inline item-filter"', 1)[1].split("</form>", 1)[0]
    assert '<input type="hidden" name="status" value="acquired">' in form
    assert 'name="sort" value="model"' in form and 'name="dir" value="desc"' in form


def test_the_plain_list_has_no_hidden_sort_fields_and_no_clear_link(signed_in):
    make_items(signed_in)
    form = get(signed_in).get_data(as_text=True).split('<form class="inline item-filter"', 1)[1]
    form = form.split("</form>", 1)[0]
    assert 'name="sort"' not in form and "Clear the filter" not in form


def test_headings_and_status_links_keep_the_filters(signed_in):
    make_items(signed_in)
    html = get(signed_in, make="Sony", **{"from": "2026-11-01"}).get_data(as_text=True)
    head = re.search(r'<a class="sort" href="([^"]*)">Model', html).group(1)
    assert "make=Sony" in head and "from=2026-11-01" in head and "sort=model" in head
    status_link = re.search(r'<a href="([^"]*)">Diagnosing</a>', html).group(1)
    assert "make=Sony" in status_link and "from=2026-11-01" in status_link


def test_the_clear_link_keeps_the_status_but_drops_the_filters(signed_in):
    make_items(signed_in)
    html = get(signed_in, make="Sony", status="acquired").get_data(as_text=True)
    link = re.search(r'<a href="([^"]*)">Clear the filter</a>', html).group(1)
    assert link == "/items?status=acquired"


def test_the_count_line_says_how_many_match(signed_in):
    make_items(signed_in)
    assert "Showing 1 to 4 of 4 items." in get(signed_in).get_data(as_text=True)
    assert "Showing 1 to 2 of 2 items that match." in get(signed_in, make="sony").get_data(
        as_text=True
    )
    assert "Showing 1 to 1 of 1 item that match." in get(signed_in, make="marantz").get_data(
        as_text=True
    )


# --- paging ---------------------------------------------------------------------------


def many(client, count):
    for number in range(count):
        day = 1 + number % 28
        add_item(
            client, make="Sony" if number % 2 else "Technics", acquired_on=f"2026-10-{day:02d}"
        )


def test_fifty_items_fit_on_a_page_with_no_paging(signed_in):
    many(signed_in, 50)
    html = get(signed_in).get_data(as_text=True)
    assert len(rows_of(signed_in, "/items")) == 50 and "pager" not in html
    assert "Showing 1 to 50 of 50 items." in html


def test_more_than_fifty_make_pages(signed_in):
    many(signed_in, 120)
    first = rows_of(signed_in, "/items?sort=code&dir=asc")
    second = rows_of(signed_in, "/items?sort=code&dir=asc&page=2")
    third = rows_of(signed_in, "/items?sort=code&dir=asc&page=3")
    assert (len(first), len(second), len(third)) == (50, 50, 20)
    assert first[0] == "R-0001" and second[0] == "R-0051" and third[0] == "R-0101"
    assert len(set(first + second + third)) == 120  # none repeated, none missing
    html = get(signed_in, sort="code", dir="asc", page=2).get_data(as_text=True)
    assert "Showing 51 to 100 of 120 items." in html and "Page 2 of 3" in html


def test_the_sort_is_applied_before_paging_so_pages_are_slices_of_one_sorted_list(signed_in):
    many(signed_in, 70)
    ordered = rows_of(signed_in, "/items?sort=acquired&dir=asc&page=1")
    ordered += rows_of(signed_in, "/items?sort=acquired&dir=asc&page=2")
    everything = rows_of(signed_in, "/items?sort=acquired&dir=asc&page=1")
    assert len(ordered) == 70 and ordered[:50] == everything
    dates = []
    for page in (1, 2):
        html = get(signed_in, sort="acquired", dir="asc", page=page).get_data(as_text=True)
        dates += re.findall(r"<td>(2026-10-\d\d)</td>", html)
    assert dates == sorted(dates) and len(dates) == 70


def test_the_filters_are_applied_before_paging_too(signed_in):
    many(signed_in, 120)
    sony = rows_of(signed_in, "/items?make=Sony&page=1") + rows_of(
        signed_in, "/items?make=Sony&page=2"
    )
    assert len(sony) == 60 and len(set(sony)) == 60
    html = get(signed_in, make="Sony", page=2).get_data(as_text=True)
    assert "Showing 51 to 60 of 60 items that match." in html and "Page 2 of 2" in html


def test_the_page_links_keep_the_filters_the_sort_and_the_status(signed_in):
    many(signed_in, 120)
    html = get(signed_in, make="Sony", sort="model", dir="desc", page=1).get_data(as_text=True)
    assert "pager" in html
    link = re.search(r'<a href="([^"]*)" rel="next">Next</a>', html)
    # 60 Sony items: two pages
    assert link and "page=2" in link.group(1)
    for part in ("make=Sony", "sort=model", "dir=desc"):
        assert part in link.group(1)
    assert 'rel="prev"' not in html
    second = get(signed_in, make="Sony", sort="model", dir="desc", page=2).get_data(as_text=True)
    assert 'rel="prev"' in second and 'rel="next"' not in second


def test_the_status_filter_is_in_the_page_links_when_one_is_chosen(signed_in):
    many(signed_in, 120)
    html = get(signed_in, status="acquired").get_data(as_text=True)
    link = re.search(r'<a href="([^"]*)" rel="next">Next</a>', html).group(1)
    assert "status=acquired" in link


def test_a_click_on_a_heading_goes_back_to_the_first_page(signed_in):
    many(signed_in, 120)
    html = get(signed_in, page=2).get_data(as_text=True)
    assert all("page=" not in h for h in re.findall(r'<a class="sort" href="([^"]*)"', html))


@pytest.mark.parametrize("page", ["0", "-1", "abc", "1.5", " ", "2 3"])
def test_a_bad_page_number_is_a_400(signed_in, page):
    assert get(signed_in, page=page).status_code == 400


def test_a_page_past_the_end_shows_the_last_page(signed_in):
    many(signed_in, 60)
    html = get(signed_in, page=99).get_data(as_text=True)
    assert "Page 2 of 2" in html and "Showing 51 to 60 of 60 items." in html


def test_an_empty_list_has_no_paging_and_no_count(signed_in):
    html = get(signed_in).get_data(as_text=True)
    assert "No items to show." in html and "pager" not in html and "Showing" not in html


# --- the helpers ----------------------------------------------------------------------


def test_paginate_edges():
    rows = list(range(120))
    assert listing.paginate(rows, 1) == (rows[:50], 1, 3)
    assert listing.paginate(rows, 3) == (rows[100:], 3, 3)
    assert listing.paginate(rows, 4)[1:] == (3, 3) and listing.paginate(rows, 0)[1] == 1
    assert listing.paginate([], 1) == ([], 1, 1)
    assert (
        listing.paginate(list(range(50)), 1)[2] == 1
        and listing.paginate(list(range(51)), 1)[2] == 2
    )
    assert listing.paginate(list(range(10)), 2, size=4) == ([4, 5, 6, 7], 2, 3)
    assert listing.paginate(list(range(10)), 3, size=4) == ([8, 9], 3, 3)


def test_filter_items_helper():
    rows = [
        {"make": "Sony", "acquired_on": "2026-01-01"},
        {"make": " sony ", "acquired_on": "2026-02-01"},
        {"make": "", "acquired_on": "2026-03-01"},
    ]
    assert len(listing.filter_items(rows, "SONY", None, None)) == 2
    assert listing.filter_items(rows, None, "2026-02-01", "2026-03-01") == rows[1:]
    assert listing.filter_items(rows, "", None, None) == rows
    assert listing.filter_items(rows, "sony", "2026-02-02", None) == []
