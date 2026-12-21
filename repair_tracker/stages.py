"""Works out what the stage bar on the item page shows. The bar has no buttons.
Waiting for parts is a hold on Diagnosing. Scrapped is an end marker after the last stage.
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
    """Turn a stored UTC time such as 2026-12-11T12:07:00Z into a local date."""
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone(zone).date()


def days_text(days: int | None) -> str:
    """Show days as words: 'today', '1 day' or '3 days'. None gives ''."""
    if days is None:
        return ""
    if days <= 0:
        return "today"
    return "1 day" if days == 1 else f"{days} days"


def short_date(value: date | None) -> str:
    """Show a date as '5 Mar 2026'. None gives ''."""
    return "" if value is None else f"{value.day} {value:%b %Y}"


def _first_entry(changes, key: str, zone: tzinfo) -> date | None:
    """Return the date the item first moved to status `key`, or None."""
    for change in changes:
        if change["to_status"] == key:
            return local_date(change["created_at"], zone)
    return None


def _last_entry(changes, key: str, zone: tzinfo) -> date | None:
    """Return the date the item last moved to status `key`, or None."""
    found = None
    for change in changes:
        if change["to_status"] == key:
            found = local_date(change["created_at"], zone)
    return found


def _days_since(then: date | None, today: date) -> int | None:
    """Return whole days from `then` to `today` (at least 0), or None if `then` is None."""
    return None if then is None else max(0, (today - then).days)


def build(current: str, changes, today: date, zone: tzinfo) -> dict:
    """Build the stage bar for an item in status `current`.
    `changes` are rows from history.list_changes, oldest first. `today` is the local date.
    """
    scrapped = current == "scrapped"
    sold = current == "sold"
    on_hold = current == "waiting_for_parts"
    position = _POSITION.get(current)

    stages = []
    for index, (key, label) in enumerate(STAGES):
        entered = _first_entry(changes, key, zone)
        if scrapped:
            # Greyed out; stages the item reached keep their tick.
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
                # Days shown only for the current stage.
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
