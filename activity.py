"""Records for actual activity, separate from schedule candidates."""
from __future__ import annotations

from datetime import date, datetime

from .emotion import BEIJING

VALID_KINDS = {"rest", "reflection", "browse", "routine", "music", "other"}
SUMMARY_TONE = {
    "quiet": "今天想把节奏放慢些。",
    "reflective": "今天有些感受值得慢慢理清。",
    "explore": "今天对新鲜的事多留了一些心。",
    "routine": "今天按自己的节奏过了一天。",
}


def observe_activity(profile: dict, *, source: str, activity_id: str, stage: str,
                     kind: str, title: str, now: datetime, shareable: bool = False):
    if stage not in {"started", "updated", "ended"} or kind not in VALID_KINDS:
        return False
    if not all(isinstance(value, str) and 1 <= len(value) <= size for value, size in (
        (source, 100), (activity_id, 150), (title, 150),
    )):
        return False
    records = profile.setdefault("activities", [])
    record = next(
        (item for item in reversed(records) if item["source"] == source and item["id"] == activity_id),
        None,
    )
    if stage == "started":
        if record is not None:
            return False
        records.append({
            "id": activity_id, "source": source, "kind": kind, "title": title,
            "started_at": now.isoformat(), "updated_at": now.isoformat(),
            "shareable": shareable is True,
        })
        profile["activities"] = records[-250:]
        return True
    if record is None or record.get("ended_at"):
        return False
    if stage == "ended":
        record["ended_at"] = now.isoformat()
        record["shareable"] = record.get("shareable", False) or shareable is True
    else:
        record.update(kind=kind, title=title)
    record["updated_at"] = now.isoformat()
    return True


def active_activity(profile: dict, now: datetime):
    for activity in reversed(profile.get("activities", [])):
        elapsed = now - datetime.fromisoformat(activity["updated_at"])
        if not activity.get("ended_at") and 0 <= elapsed.total_seconds() <= 4 * 3600:
            return activity
    return None


def close_day(profile: dict, day: date, emotion: dict):
    """Build the private day record once from completed activity receipts."""
    archives = profile.setdefault("day_records", {})
    key = day.isoformat()
    if key in archives:
        return False
    completed = [
        item for item in profile.get("activities", [])
        if item.get("ended_at") and item.get("outcome") not in {"failed", "empty", "interrupted"}
        and datetime.fromisoformat(item["ended_at"]).astimezone(BEIJING).date() == day
    ]
    if not completed:
        return False
    evidence = [item["title"] for item in completed]
    tone = SUMMARY_TONE[emotion["activity_preference"]]
    archives[key] = {
        "date": key,
        "diary": f"{tone}\n今天做完的事有：{'、'.join(evidence)}。",
        "review": f"{tone}\n今天有 {len(evidence)} 项活动留下完成记录。"
                  f"收尾时记录的心境是{emotion['mood']}。",
        "evidence": evidence,
        "generated_by": "template",
        "mood": emotion["mood"],
        "preference": emotion["activity_preference"],
    }
    return True
