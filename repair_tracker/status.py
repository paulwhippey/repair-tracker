"""Item statuses and which moves between them are allowed."""

STATUSES = (
    "acquired",
    "diagnosing",
    "waiting_for_parts",
    "repaired",
    "listed",
    "sold",
    "scrapped",
)

LABELS = {
    "acquired": "Acquired",
    "diagnosing": "Diagnosing",
    "waiting_for_parts": "Waiting for parts",
    "repaired": "Repaired",
    "listed": "Listed",
    "sold": "Sold",
    "scrapped": "Scrapped",
}

# Each status maps to the statuses it may move to. Sold and scrapped are final.
TRANSITIONS = {
    "acquired": {"diagnosing"},
    "diagnosing": {"waiting_for_parts", "repaired", "scrapped"},
    "waiting_for_parts": {"diagnosing", "scrapped"},
    "repaired": {"listed"},
    "listed": {"sold"},
    "sold": set(),
    "scrapped": set(),
}


def can_move(current: str, new: str) -> bool:
    """Return True if an item may move from status `current` to `new`."""
    return new in TRANSITIONS.get(current, set())


def allowed_next(current: str) -> list[str]:
    """Return the statuses an item can move to from `current`, in the usual order."""
    return [status for status in STATUSES if can_move(current, status)]
