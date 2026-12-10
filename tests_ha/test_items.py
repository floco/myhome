"""Tests for mapping the chores document to to-do items."""

from datetime import date, datetime
from zoneinfo import ZoneInfo

from homeassistant.components.todo import TodoItemStatus

from custom_components.myhome.items import build_items, chore_id_from_uid, make_uid

NOW = datetime(2026, 12, 9, 10, 0, tzinfo=ZoneInfo("Europe/Brussels"))


def chore(cid, due, name=None, emoji="🧹", description=""):
    return {
        "id": cid,
        "name": name or cid,
        "emoji": emoji,
        "nextDueDate": due,
        "description": description,
    }


def doc(*chores, assignments=()):
    return {"chores": list(chores), "assignments": list(assignments), "completions": []}


def uids(items):
    return [i.uid for i in items]


def test_includes_overdue_and_within_window():
    d = doc(
        chore("over", "2026-12-01T00:00:00Z"),
        chore("day7", "2026-12-16T00:00:00Z"),
        chore("day8", "2026-12-17T00:00:00Z"),
    )
    assert uids(build_items(d, NOW, 7)) == ["over@2026-12-01#0", "day7@2026-12-16#0"]


def test_window_zero_days():
    d = doc(
        chore("over", "2026-12-01T00:00:00Z"),
        chore("today", "2026-12-09T20:00:00Z"),
        chore("tomorrow", "2026-12-10T00:00:00Z"),
    )
    assert uids(build_items(d, NOW, 0)) == ["over@2026-12-01#0", "today@2026-12-09#0"]


def test_assignment_earliest_due_wins():
    d = doc(
        chore("c1", "2026-12-30T00:00:00Z"),
        assignments=[
            {"id": "a1", "choreId": "c1", "nextDueDate": "2026-12-20T00:00:00Z"},
            {"id": "a2", "choreId": "c1", "nextDueDate": "2026-12-11T00:00:00Z"},
            {"id": "a3", "choreId": "other", "nextDueDate": "2026-12-01T00:00:00Z"},
        ],
    )
    [item] = build_items(d, NOW, 7)
    assert item.due == date(2026, 12, 11)


def test_assignment_empty_due_falls_back_to_chore():
    d = doc(
        chore("c1", "2026-12-12T00:00:00Z"),
        assignments=[{"id": "a1", "choreId": "c1", "nextDueDate": ""}],
    )
    [item] = build_items(d, NOW, 7)
    assert item.due == date(2026, 12, 12)


def test_unparseable_and_empty_dates():
    d = doc(
        chore("bad", "garbage"),
        chore("empty", ""),
        assignments=[{"id": "a1", "choreId": "empty", "nextDueDate": "2026-12-10T00:00:00Z"}],
    )
    assert uids(build_items(d, NOW, 7)) == ["empty@2026-12-10#0"]


def test_timezone_conversion():
    [item] = build_items(doc(chore("c1", "2026-12-09T23:30:00Z")), NOW, 7)
    assert item.due == date(2026, 12, 10)


def test_summary_uid_description():
    d = doc(
        chore("c1", "2026-12-11T00:00:00Z", name="Vacuum", emoji="🧹", description="  x" * 150),
        chore("c2", "2026-12-12T00:00:00Z", name="Windows", emoji=" ", description=""),
    )
    a, b = build_items(d, NOW, 7)
    assert a.summary == "🧹 Vacuum"
    assert a.uid == "c1@2026-12-11#0"
    assert a.status == TodoItemStatus.NEEDS_ACTION
    assert a.description == ("  x" * 150).strip()[:200]
    assert len(a.description) == 200
    assert b.summary == "Windows"
    assert b.description is None


def test_sorted_by_due_then_name():
    d = doc(
        chore("c1", "2026-12-12T00:00:00Z", name="beta"),
        chore("c2", "2026-12-12T00:00:00Z", name="Alpha"),
        chore("c3", "2026-12-10T00:00:00Z", name="zeta"),
    )
    assert uids(build_items(d, NOW, 7)) == ["c3@2026-12-10#0", "c2@2026-12-12#0", "c1@2026-12-12#0"]


def test_uid_roundtrip():
    assert chore_id_from_uid(make_uid("a@b", date(2026, 1, 2), 3)) == "a@b"


def test_none_doc_is_empty():
    assert build_items(None, NOW, 7) == []


def test_uid_changes_with_each_completion():
    """A completion that reschedules to the same date must still change the uid."""
    before = doc(chore("c1", "2026-12-11T00:00:00Z"))
    after = {**before, "completions": [{"id": "x", "choreId": "c1"}, {"id": "y", "choreId": "other"}]}
    [b] = build_items(before, NOW, 7)
    [a] = build_items(after, NOW, 7)
    assert b.due == a.due
    assert (b.uid, a.uid) == ("c1@2026-12-11#0", "c1@2026-12-11#1")
