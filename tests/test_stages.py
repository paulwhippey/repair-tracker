from datetime import date
from zoneinfo import ZoneInfo

import pytest

from repair_tracker import stages, status

LONDON = ZoneInfo("Europe/London")
TODAY = date(2026, 12, 20)


def change(to_status, when="2026-12-10T10:00:00Z"):
    return {"to_status": to_status, "created_at": when}


def states(bar):
    return [stage["state"] for stage in bar["stages"]]


def stage(bar, key):
    return next(s for s in bar["stages"] if s["key"] == key)


def build(current, changes=(), today=TODAY):
    return stages.build(current, list(changes), today, LONDON)


# --- which stage is which -------------------------------------------------------------


def test_the_five_stages_are_in_order_and_waiting_for_parts_is_not_one_of_them():
    bar = build("acquired")
    assert [s["key"] for s in bar["stages"]] == [
        "acquired",
        "diagnosing",
        "repaired",
        "listed",
        "sold",
    ]
    assert "waiting_for_parts" not in [s["key"] for s in bar["stages"]]


@pytest.mark.parametrize(
    ("current", "expected"),
    [
        ("acquired", ["current", "todo", "todo", "todo", "todo"]),
        ("diagnosing", ["done", "current", "todo", "todo", "todo"]),
        ("waiting_for_parts", ["done", "hold", "todo", "todo", "todo"]),
        ("repaired", ["done", "done", "current", "todo", "todo"]),
        ("listed", ["done", "done", "done", "current", "todo"]),
        ("sold", ["done", "done", "done", "done", "done"]),
    ],
)
def test_each_status_ticks_the_stages_before_it(current, expected):
    assert states(build(current)) == expected


def test_a_sold_item_is_finished_and_has_no_current_stage():
    bar = build("sold")
    assert bar["finished"] is True and bar["stopped"] is False
    assert "current" not in states(bar)


# --- the bar is for looking at ---------------------------------------------------------


@pytest.mark.parametrize("current", status.STATUSES)
def test_the_bar_data_holds_only_what_is_needed_to_draw_it(current):
    # The bar has no controls. The status is changed with the drop-down, so nothing here says
    # what could be clicked. If a control is added again, this fails and says so.
    bar = build(current, [change("acquired")])
    assert set(bar) == {
        "stages",
        "current",
        "finished",
        "stopped",
        "on_hold",
        "hold_since",
        "hold_days",
        "scrapped_on",
    }
    for one in bar["stages"]:
        assert set(one) == {"key", "label", "state", "entered", "days"}


# --- scrapped -------------------------------------------------------------------------


def test_a_scrapped_item_is_greyed_out_but_keeps_the_ticks_it_earned():
    history = [
        change("acquired", "2026-12-01T09:00:00Z"),
        change("diagnosing", "2026-12-02T09:00:00Z"),
        change("scrapped", "2026-12-05T09:00:00Z"),
    ]
    bar = build("scrapped", history)
    assert bar["stopped"] is True and bar["finished"] is True
    assert states(bar) == ["stopped-done", "stopped-done", "stopped", "stopped", "stopped"]
    assert bar["scrapped_on"] == date(2026, 12, 5)
    assert all(s["days"] is None for s in bar["stages"])  # no stage is current


# --- dates ----------------------------------------------------------------------------


def test_each_stage_shows_the_date_it_was_first_entered():
    history = [
        change("acquired", "2026-12-01T09:00:00Z"),
        change("diagnosing", "2026-12-03T09:00:00Z"),
        change("repaired", "2026-12-09T09:00:00Z"),
    ]
    bar = build("repaired", history)
    assert [s["entered"] for s in bar["stages"]] == [
        date(2026, 12, 1),
        date(2026, 12, 3),
        date(2026, 12, 9),
        None,
        None,
    ]


def test_a_stage_with_no_record_still_shows_as_done_without_a_date():
    bar = build(
        "repaired",
        [change("acquired", "2026-12-01T09:00:00Z"), change("repaired", "2026-12-09T09:00:00Z")],
    )
    assert stage(bar, "diagnosing")["state"] == "done"
    assert stage(bar, "diagnosing")["entered"] is None


def test_no_history_at_all_does_not_break_the_bar():
    bar = build("diagnosing", [])
    assert states(bar) == ["done", "current", "todo", "todo", "todo"]
    assert all(s["entered"] is None and s["days"] is None for s in bar["stages"])


def test_dates_are_in_uk_time_across_the_summer_clock_change():
    # 23:30 UTC on 1 July is 00:30 on 2 July in London, where summer time is an hour ahead.
    summer = build("acquired", [change("acquired", "2026-07-01T23:30:00Z")], today=date(2026, 7, 5))
    assert stage(summer, "acquired")["entered"] == date(2026, 7, 2)
    winter = build(
        "acquired", [change("acquired", "2026-12-01T23:30:00Z")], today=date(2026, 12, 5)
    )
    assert stage(winter, "acquired")["entered"] == date(2026, 12, 1)


def test_days_in_the_current_stage_count_calendar_days():
    history = [
        change("acquired", "2026-12-01T09:00:00Z"),
        change("diagnosing", "2026-12-17T23:59:00Z"),
    ]
    bar = build("diagnosing", history, today=date(2026, 12, 20))
    assert stage(bar, "diagnosing")["days"] == 3
    assert stage(bar, "acquired")["days"] is None  # only the current stage shows days


def test_days_are_never_negative():
    bar = build("acquired", [change("acquired", "2026-12-25T09:00:00Z")], today=date(2026, 12, 20))
    assert stage(bar, "acquired")["days"] == 0


def test_a_stage_entered_twice_counts_from_the_first_time():
    # Diagnosing, then waiting for parts, then back to diagnosing. The stage began the first time.
    history = [
        change("acquired", "2026-12-01T09:00:00Z"),
        change("diagnosing", "2026-12-02T09:00:00Z"),
        change("waiting_for_parts", "2026-12-04T09:00:00Z"),
        change("diagnosing", "2026-12-10T09:00:00Z"),
    ]
    bar = build("diagnosing", history)
    assert stage(bar, "diagnosing")["entered"] == date(2026, 12, 2)
    assert stage(bar, "diagnosing")["days"] == 18


def test_the_hold_counts_from_the_latest_time_it_began():
    history = [
        change("acquired", "2026-12-01T09:00:00Z"),
        change("diagnosing", "2026-12-02T09:00:00Z"),
        change("waiting_for_parts", "2026-12-04T09:00:00Z"),
        change("diagnosing", "2026-12-06T09:00:00Z"),
        change("waiting_for_parts", "2026-12-15T09:00:00Z"),
    ]
    bar = build("waiting_for_parts", history)
    assert bar["on_hold"] is True
    assert bar["hold_since"] == date(2026, 12, 15) and bar["hold_days"] == 5
    assert stage(bar, "diagnosing")["days"] == 18  # but the stage itself began on the 2nd


def test_hold_details_are_empty_when_not_on_hold():
    bar = build("diagnosing", [change("waiting_for_parts")])
    assert bar["on_hold"] is False and bar["hold_since"] is None and bar["hold_days"] is None


# --- the wording ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("days", "text"),
    [(None, ""), (-3, "today"), (0, "today"), (1, "1 day"), (2, "2 days"), (30, "30 days")],
)
def test_days_text(days, text):
    assert stages.days_text(days) == text


def test_short_date():
    assert stages.short_date(date(2026, 12, 3)) == "3 Dec 2026"
    assert stages.short_date(date(2026, 1, 15)) == "15 Jan 2026"
    assert stages.short_date(None) == ""
