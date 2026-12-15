"""What the stage bar on the item page shows, worked out from the item and its history.

This is plain data in and plain data out, with nothing from the web in it, so every status can
be tested directly. The template only draws what it is given.

The bar is for looking at. It has no buttons. The status is changed with the drop-down on the
item page, and the rules about which moves are allowed are in status.py and
items.change_status.

There are five stages: Acquired, Diagnosing, Repaired, Listed and Sold. Waiting for parts is
not a stage. The flow goes from Diagnosing to Waiting for parts and back to Diagnosing, never
straight on, so it is drawn as a hold on the Diagnosing stage. Scrapped is an end, reached from
Diagnosing, and is drawn as a marker after the last stage.
"""

from datetime import date, datetime, tzinfo

STAGES = (
    ("acquired", "Acquired"),
    ("diagnosing", "Diagnosing"),
    ("repaired", "Repaired"),
    ("listed", "Listed"),
    ("sold", "Sold"),
)
_KEYS = [key for key, _ in STAGES]
# Where each status sits along the bar. Waiting for parts is a hold on Diagnosing.
_POSITION = {"acquired": 0, "diagnosing": 1, "waiting_for_parts": 1, "repaired": 2, "listed": 3}


def local_date(stamp: str, zone: tzinfo) -> date:
    """A stored UTC time such as 2026-12-11T12:07:00Z, as a date in the local time zone."""
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone(zone).date()


def days_text(days: int | None) -> str:
    if days is None:
        return ""
    if days <= 0:
        return "today"
    return "1 day" if days == 1 else f"{days} days"


def short_date(value: date | None) -> str:
    return "" if value is None else f"{value.day} {value:%b %Y}"


def _first_entry(changes, key: str, zone: tzinfo) -> date | None:
    for change in changes:
        if change["to_status"] == key:
            return local_date(change["created_at"], zone)
    return None


def _last_entry(changes, key: str, zone: tzinfo) -> date | None:
    found = None
    for change in changes:
        if change["to_status"] == key:
            found = local_date(change["created_at"], zone)
    return found


def _days_since(then: date | None, today: date) -> int | None:
    return None if then is None else max(0, (today - then).days)


def build(current: str, changes, today: date, zone: tzinfo) -> dict:
    """The bar for an item that is in status `current`, with its history `changes`.

    `changes` are the rows from history.list_changes, oldest first. `today` is today's date
    where the person is, so that days in a stage count by the calendar and not by 24 hours.
    """
    scrapped = current == "scrapped"
    sold = current == "sold"
    on_hold = current == "waiting_for_parts"
    position = _POSITION.get(current)

    stages = []
    for index, (key, label) in enumerate(STAGES):
        entered = _first_entry(changes, key, zone)
        if scrapped:
            # Greyed out. A stage the item got to keeps its tick.
            state = "stopped-done" if entered is not None else "stopped"
        elif sold:
            state = "done"
        elif index < position:
            state = "done"
        elif index == position:
            state = "hold" if on_hold else "current"
        else:
            state = "todo"
        is_current = state in ("current", "hold")
        stages.append(
            {
                "key": key,
                "label": label,
                "state": state,
                "entered": entered,
                # Days are shown only for the stage the item is in now.
                "days": _days_since(entered, today) if is_current else None,
            }
        )

    hold_since = _last_entry(changes, "waiting_for_parts", zone) if on_hold else None
    scrapped_on = _last_entry(changes, "scrapped", zone) if scrapped else None
    return {
        "stages": stages,
        "current": current,
        "finished": sold or scrapped,
        "stopped": scrapped,
        "on_hold": on_hold,
        "hold_since": hold_since,
        "hold_days": _days_since(hold_since, today),
        "scrapped_on": scrapped_on,
    }
