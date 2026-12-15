import pytest

from repair_tracker import sorting
from repair_tracker.sorting import ASC, DESC, Column, SortError

NAME = Column("name", "Name", lambda r: sorting.text_key(r["name"]))
AMOUNT = Column("amount", "Amount", lambda r: r["amount"])
COLUMNS = (NAME, AMOUNT)


def names(rows):
    return [r["name"] for r in rows]


# --- reading the address --------------------------------------------------------------


def test_defaults_are_used_when_the_address_has_no_sort():
    assert sorting.parse({}, COLUMNS, "amount", DESC) == (AMOUNT, DESC)


def test_sort_and_direction_are_read_from_the_address():
    assert sorting.parse({"sort": "name", "dir": "asc"}, COLUMNS, "amount", DESC) == (NAME, ASC)


def test_a_direction_alone_changes_the_default_column():
    assert sorting.parse({"dir": "asc"}, COLUMNS, "amount", DESC) == (AMOUNT, ASC)


@pytest.mark.parametrize(
    "args",
    [
        {"sort": "nope"},
        {"sort": ""},
        {"sort": "name; DROP TABLE items"},
        {"sort": "name' OR '1'='1"},
        {"sort": "NAME"},
        {"sort": " name"},
        {"sort": "name", "dir": "up"},
        {"sort": "name", "dir": "ASC"},
        {"dir": ""},
        {"dir": "asc; DROP TABLE items"},
    ],
)
def test_anything_not_in_the_fixed_list_is_refused(args):
    with pytest.raises(SortError):
        sorting.parse(args, COLUMNS, "name", ASC)


# --- sorting --------------------------------------------------------------------------


ROWS = [
    {"name": "bravo", "amount": 2},
    {"name": "Alpha", "amount": 3},
    {"name": "charlie", "amount": 1},
]


def test_text_sorts_ignoring_case_in_both_directions():
    assert names(sorting.sort_rows(ROWS, NAME, ASC)) == ["Alpha", "bravo", "charlie"]
    assert names(sorting.sort_rows(ROWS, NAME, DESC)) == ["charlie", "bravo", "Alpha"]


def test_numbers_sort_as_numbers_not_text():
    rows = [{"name": str(n), "amount": n} for n in (10, 9, 100, 1)]
    assert [r["amount"] for r in sorting.sort_rows(rows, AMOUNT, ASC)] == [1, 9, 10, 100]
    assert [r["amount"] for r in sorting.sort_rows(rows, AMOUNT, DESC)] == [100, 10, 9, 1]


def test_accents_and_capitals_are_ignored_so_they_sort_where_a_person_expects():
    # By character code, an e with an accent comes after z, which would put these after Zebra.
    rows = [
        {"name": "Zebra", "amount": 1},
        {"name": "\u00c9CLAIR", "amount": 2},
        {"name": "\u00e9a", "amount": 3},
    ]
    assert names(sorting.sort_rows(rows, NAME, ASC)) == ["\u00e9a", "\u00c9CLAIR", "Zebra"]
    assert names(sorting.sort_rows(rows, NAME, DESC)) == ["Zebra", "\u00c9CLAIR", "\u00e9a"]
    assert sorting.text_key("\u00c9CLAIR") == sorting.text_key("eclair") == "eclair"


def test_a_name_with_and_without_an_accent_counts_as_a_tie():
    rows = [
        {"name": "Zo\u00eb", "amount": 1},
        {"name": "Zoe", "amount": 2},
        {"name": "Zoa", "amount": 3},
    ]
    assert names(sorting.sort_rows(rows, NAME, ASC)) == ["Zoa", "Zo\u00eb", "Zoe"]  # tie in order


def test_text_that_is_not_latin_is_left_alone():
    assert sorting.text_key("\u65e5\u672c\u8a9e") == "\u65e5\u672c\u8a9e"
    assert sorting.text_key("\u0394\u03b5\u03b9") == "\u03b4\u03b5\u03b9"


def test_rows_with_nothing_in_the_column_go_last_in_both_directions():
    rows = [
        {"name": "b", "amount": 5},
        {"name": "", "amount": 9},
        {"name": "a", "amount": 1},
        {"name": None, "amount": 4},
    ]
    assert names(sorting.sort_rows(rows, NAME, ASC))[:2] == ["a", "b"]
    assert names(sorting.sort_rows(rows, NAME, DESC))[:2] == ["b", "a"]
    for direction in (ASC, DESC):
        assert [r["amount"] for r in sorting.sort_rows(rows, NAME, direction)][2:] == [9, 4]


def test_zero_is_a_real_value_not_missing():
    rows = [{"name": "a", "amount": 0}, {"name": "b", "amount": None}, {"name": "c", "amount": 5}]
    assert names(sorting.sort_rows(rows, AMOUNT, ASC)) == ["a", "c", "b"]
    assert names(sorting.sort_rows(rows, AMOUNT, DESC)) == ["c", "a", "b"]


def test_ties_keep_the_order_the_rows_arrived_in_whichever_way_it_sorts():
    rows = [{"name": f"row{i}", "amount": 1 if i % 2 else 2} for i in range(8)]
    ascending = names(sorting.sort_rows(rows, AMOUNT, ASC))
    descending = names(sorting.sort_rows(rows, AMOUNT, DESC))
    assert ascending == ["row1", "row3", "row5", "row7", "row0", "row2", "row4", "row6"]
    assert descending == ["row0", "row2", "row4", "row6", "row1", "row3", "row5", "row7"]


def test_sorting_does_not_change_the_list_it_was_given():
    rows = list(ROWS)
    sorting.sort_rows(rows, NAME, ASC)
    assert rows == ROWS


def test_an_empty_list_is_fine():
    assert sorting.sort_rows([], NAME, ASC) == []


@pytest.mark.parametrize(
    ("text", "expected"), [("  Hello ", "hello"), ("", None), ("   ", None), (None, None)]
)
def test_text_key(text, expected):
    assert sorting.text_key(text) == expected


# --- the headings ---------------------------------------------------------------------


def make_url(**args):
    return "/list?" + "&".join(f"{k}={v}" for k, v in sorted(args.items()))


def test_the_current_column_shows_an_arrow_and_reverses_when_clicked():
    heads = {h["key"]: h for h in sorting.headings(COLUMNS, "name", ASC, make_url)}
    assert heads["name"]["arrow"] == "\u25b2" and heads["name"]["aria_sort"] == "ascending"
    assert heads["name"]["url"] == "/list?dir=desc&sort=name"
    heads = {h["key"]: h for h in sorting.headings(COLUMNS, "name", DESC, make_url)}
    assert heads["name"]["arrow"] == "\u25bc" and heads["name"]["aria_sort"] == "descending"
    assert heads["name"]["url"] == "/list?dir=asc&sort=name"


def test_other_columns_have_no_arrow_and_sort_ascending_when_clicked():
    other = {h["key"]: h for h in sorting.headings(COLUMNS, "name", DESC, make_url)}["amount"]
    assert other["arrow"] == "" and other["aria_sort"] == ""
    assert other["url"] == "/list?dir=asc&sort=amount"


def test_filters_are_carried_through_a_click():
    heads = sorting.headings(COLUMNS, "name", ASC, make_url, {"status": "sold"})
    assert all("status=sold" in h["url"] for h in heads)


def test_a_filter_cannot_override_the_sort_in_a_link():
    heads = sorting.headings(COLUMNS, "name", ASC, make_url, {"sort": "evil", "dir": "evil"})
    assert all("evil" not in h["url"] for h in heads)
