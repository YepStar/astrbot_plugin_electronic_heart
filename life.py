from __future__ import annotations

from datetime import date, datetime, time, timedelta

PREFERENCE_ORDER = {
    "quiet": {"rest": 0, "reflection": 1, "browse": 3},
    "reflective": {"reflection": 0, "rest": 1, "browse": 3},
    "explore": {"browse": 0, "reflection": 1, "rest": 2},
}


def choose_activity(plan, now: datetime, preference: str):
    """Choose an eligible activity, preserving all confirmed slots."""
    available = []
    for slot in plan:
        slot_day = date.fromisoformat(slot["date"]) if slot.get("date") else None
        start = time.fromisoformat(slot["start"])
        end = time.fromisoformat(slot["end"])
        current = now.time()
        if start < end:
            active = start <= current < end and (slot_day is None or slot_day == now.date())
        else:
            local_day = now.date() - timedelta(days=current < end)
            active = (current >= start or current < end) and (slot_day is None or slot_day == local_day)
        if active:
            available.append(slot)
    if fixed := next((slot for slot in available if slot["fixed"]), None):
        return fixed
    rank = PREFERENCE_ORDER.get(preference, {})
    return min(available, key=lambda slot: rank.get(slot["kind"], 2), default=None)


def validate_plan(raw):
    if not isinstance(raw, list) or len(raw) > 48:
        raise ValueError("日程须为不超过 48 项的列表")
    result = []
    ids = set()
    for slot in raw:
        if not isinstance(slot, dict):
            raise ValueError("日程项须为对象")
        key = slot.get("id", "")
        title = slot.get("title", "")
        if not isinstance(key, str) or not key or len(key) > 64 or key in ids:
            raise ValueError("日程项需要不重复的 id")
        if not isinstance(title, str) or not title.strip() or len(title) > 150:
            raise ValueError("日程项需要 1–150 字的标题")
        start = time.fromisoformat(slot["start"])
        end = time.fromisoformat(slot["end"])
        if (start == end or start.tzinfo is not None or end.tzinfo is not None
                or start.second or end.second or start.microsecond or end.microsecond):
            raise ValueError("日程时间须为不同的北京时间")
        kind = slot.get("kind", "routine")
        fixed = slot.get("fixed", False)
        if kind not in {"rest", "reflection", "browse", "routine"} or type(fixed) is not bool:
            raise ValueError("活动类型或固定标记无效")
        ids.add(key)
        day = date.fromisoformat(slot["date"]).isoformat() if slot.get("date") else ""
        result.append({
            "id": key, "title": title.strip(), "start": start.isoformat(timespec="minutes"),
            "end": end.isoformat(timespec="minutes"), "kind": kind, "fixed": fixed, "date": day,
        })
    return result
