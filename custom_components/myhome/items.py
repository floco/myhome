"""Turn a My Home chores document into Home Assistant to-do items."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from homeassistant.components.todo import TodoItem, TodoItemStatus

DESCRIPTION_MAX = 200


def _parse(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def effective_due(chore: dict, assignments: list[dict]) -> datetime | None:
    """Earliest due date among the chore's assignments, else the chore's own."""
    dues = [
        d
        for a in assignments
        if a.get("choreId") == chore.get("id")
        and (d := _parse(a.get("nextDueDate"))) is not None
    ]
    return min(dues) if dues else _parse(chore.get("nextDueDate"))


def make_uid(chore_id: str, due: date, completions: int) -> str:
    """The uid changes with every completion (even one that reschedules to the
    same date), so a stale or duplicate completion never matches an item."""
    return f"{chore_id}@{due.isoformat()}#{completions}"


def chore_id_from_uid(uid: str) -> str:
    return uid.rpartition("#")[0].rpartition("@")[0]


def build_items(doc: dict | None, now: datetime, days_ahead: int) -> list[TodoItem]:
    """Chores overdue or due within `days_ahead` days of `now` (HA's time zone)."""
    if doc is None:
        return []
    last_day = now.date() + timedelta(days=days_ahead)
    assignments = doc.get("assignments") or []
    done: dict[str, int] = {}
    for c in doc.get("completions") or []:
        done[c.get("choreId")] = done.get(c.get("choreId"), 0) + 1
    rows: list[tuple[date, str, TodoItem]] = []
    for chore in doc.get("chores") or []:
        due_dt = effective_due(chore, assignments)
        if due_dt is None:
            continue
        due_date = due_dt.astimezone(now.tzinfo).date()
        if due_date > last_day:
            continue
        name = chore.get("name", "")
        emoji = (chore.get("emoji") or "").strip()
        description = (chore.get("description") or "").strip()[:DESCRIPTION_MAX]
        rows.append(
            (
                due_date,
                name.casefold(),
                TodoItem(
                    uid=make_uid(chore["id"], due_date, done.get(chore["id"], 0)),
                    summary=f"{emoji} {name}" if emoji else name,
                    status=TodoItemStatus.NEEDS_ACTION,
                    due=due_date,
                    description=description or None,
                ),
            )
        )
    rows.sort(key=lambda r: (r[0], r[1]))
    return [r[2] for r in rows]
