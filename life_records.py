"""Dated receipts and grounded diary derivatives for the life simulation."""
from __future__ import annotations

from datetime import datetime, timedelta
from hashlib import sha256

from .emotion import BEIJING


def conversation_receipts(profile, now):
    """Close sustained private exchanges in fixed Beijing half-hour windows."""
    groups = {}
    oldest = now - timedelta(days=1)
    for turn in profile.get("turn_context", []):
        if turn.get("role") not in {"user", "assistant"} or not isinstance(turn.get("at"), (int, float)):
            continue
        at = datetime.fromtimestamp(turn["at"], BEIJING)
        if not oldest <= at <= now:
            continue
        start = at.replace(minute=at.minute // 30 * 30, second=0, microsecond=0)
        if start + timedelta(minutes=30) <= now:
            groups.setdefault(start.isoformat(), []).append((at, turn["role"], turn["text"]))
    records = profile.get("activities", [])
    known = {(row.get("source"), row.get("id")) for row in records}
    created = []
    for key, turns in sorted(groups.items()):
        if ("conversation", key) in known:
            continue
        if len({text for _, role, text in turns if role == "user"}) < 3 or not any(role == "assistant" for _, role, _ in turns):
            continue
        first, last = min(row[0] for row in turns), max(row[0] for row in turns)
        created.append({"source": "conversation", "id": key, "kind": "other",
                        "title": f"和主要用户持续交谈（{first:%H:%M}–{last:%H:%M}）",
                        "started_at": first.isoformat(), "ended_at": last.isoformat(),
                        "updated_at": last.isoformat(), "shareable": False})
    if created:
        profile["activities"] = [*records, *created][-250:]
    return bool(created)


def diary_fingerprint(body):
    return sha256(body.encode("utf-8")).hexdigest()


def diary_derivatives(raw, body):
    result = {}
    for field, limit in (("imagery", 6), ("threads", 3), ("open_items", 2)):
        rows = raw.get(field)
        if not isinstance(rows, list):
            raise ValueError("日记线索格式无效")
        kept = []
        for quote in rows:
            if isinstance(quote, str) and 2 <= len(quote) <= 100 and quote in body and quote not in kept:
                kept.append(quote)
            if len(kept) == limit:
                break
        result[field] = kept
    return result


def recent_derivatives(profile, day):
    first = (day - timedelta(days=7)).isoformat()
    return [row["derivatives"] for stamp, row in sorted(profile.get("day_records", {}).items(), reverse=True)
            if first <= stamp <= day.isoformat() and row.get("derivatives")][:3]


def diary_hint(profile, day):
    rows = recent_derivatives(profile, day)
    lines = []
    for field, label in (("threads", "此前日记的连续线索"), ("open_items", "此前日记记下的未完事项")):
        values = list(dict.fromkeys(text for row in rows for text in row[field]))[:3]
        if values:
            lines.append(f"{label}：{'／'.join(values)}")
    if lines:
        lines.append("这些是过去的私密记录，供自然承接。不要当作今天发生的事、用户承诺或可以主动分享的素材。")
    return "\n".join(lines)
