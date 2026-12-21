import pytest

from repair_tracker import status


def test_every_status_has_a_label_and_transition_entry():
    assert set(status.LABELS) == set(status.STATUSES) == set(status.TRANSITIONS)


@pytest.mark.parametrize(
    ("current", "new"),
    [
        ("acquired", "diagnosing"),
        ("diagnosing", "waiting_for_parts"),
        ("waiting_for_parts", "diagnosing"),
        ("waiting_for_parts", "scrapped"),
        ("diagnosing", "repaired"),
        ("diagnosing", "scrapped"),
        ("repaired", "listed"),
        ("listed", "sold"),
    ],
)
def test_allowed_moves(current, new):
    assert status.can_move(current, new)


@pytest.mark.parametrize(
    ("current", "new"),
    [
        ("acquired", "sold"),
        ("acquired", "repaired"),
        ("sold", "acquired"),
        ("sold", "listed"),
        ("scrapped", "diagnosing"),
        ("repaired", "diagnosing"),
        ("waiting_for_parts", "repaired"),
        ("waiting_for_parts", "listed"),
        ("waiting_for_parts", "waiting_for_parts"),
        ("diagnosing", "diagnosing"),
        ("diagnosing", "nonsense"),
        ("nonsense", "diagnosing"),
    ],
)
def test_refused_moves(current, new):
    assert not status.can_move(current, new)


def test_sold_and_scrapped_are_the_end():
    assert status.allowed_next("sold") == []
    assert status.allowed_next("scrapped") == []


def test_allowed_next_keeps_the_usual_order():
    assert status.allowed_next("diagnosing") == ["waiting_for_parts", "repaired", "scrapped"]
    assert status.allowed_next("waiting_for_parts") == ["diagnosing", "scrapped"]
