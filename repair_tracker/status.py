"""The life of an item, and which moves between statuses are allowed."""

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

# Each status maps to the statuses it may move to. Sold and scrapped are the end.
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
    return new in TRANSITIONS.get(current, set())


def allowed_next(current: str) -> list[str]:
    """The statuses an item can move to, in the usual order."""
    return [s for s in STATUSES if can_move(current, s)]
