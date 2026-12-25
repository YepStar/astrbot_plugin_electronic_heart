"""Per-persona operational counts. Persist metadata only, never prompts or replies."""
from datetime import timedelta

from .proactive_motive import waiting as motive_waiting

EXPLICIT = {"reminder", "weather"}
CONFIRMED = {"delivered", "archived"}
LEGACY_WAIT_REASONS = {
    "当前不在允许触达的时段", "私聊空闲期未到", "最短触达间隔未到", "未回应降速中", "已达到每日触达上限",
    "主动私聊已关闭", "上一条已送达，等待归档", "等待用户回应或确认上一条送达", "等待合适的时机",
    "当前心境偏向安静，暂缓普通主动", "暂无可用候选", "此候选已有发送记录", "近两天内已经触达过相似话题",
}


def legacy_wait(row):
    reason = row.get("reason", "")
    return row.get("status") == "blocked" and (reason in LEGACY_WAIT_REASONS
                                               or reason.startswith("连续 ") and reason.endswith(" 次未回应，等待新消息"))


def last_contact_at(profile):
    current = profile.get("proactive_delivery") or {}
    if current.get("started_at"):
        return current["started_at"]
    return max((row.get("started_at") or 0 for row in profile.get("proactive_receipts", [])
                if row.get("status") in CONFIRMED | {"reserved", "unconfirmed"}), default=0)


def unanswered(profile, settings):
    inbound = (profile.get("emotion") or {}).get("last_inbound") or 0
    current = profile.get("proactive_delivery") or {}
    rows = profile.get("proactive_receipts") or ([current] if current else [])
    count = sum(row.get("started_at", 0) > inbound and row.get("status") in CONFIRMED
                and (row.get("source_key") or [""])[0] not in EXPLICIT for row in rows)
    start = settings.get("unanswered_start", 1)
    pause = settings.get("unanswered_pause_after", 20)
    max_multiplier = settings.get("unanswered_max_percent", 220) / 100
    multiplier = min(max_multiplier, 1 + max(0, count - start + 1) * .35)
    return count, multiplier, bool(pause and count >= pause)


def audit(profile, now, status, reason, source=None):
    source = source or {}
    row = {"at": now.timestamp(), "day": now.date().isoformat(), "status": status, "reason": reason,
           "source": source.get("candidate_kind") or source.get("source") or "",
           "title": str(source.get("title") or "")[:160]}
    entries = profile.setdefault("proactive_audit", [])
    if status == "blocked":
        for item in reversed(entries[-16:]):
            if row["at"] - item["at"] >= 900:
                break
            if all(item.get(key) == row[key] for key in ("status", "reason", "source", "title")):
                return False
    profile["proactive_audit"] = [*entries[-2399:], row]
    return True


def count_usage(profile, now, task, provider, usage):
    values = {field: getattr(usage, field, None) for field in ("input", "output", "input_cached")}
    reported = all(type(values[field]) is int and values[field] >= 0 for field in ("input", "output"))
    cached = values["input_cached"]
    rows = profile.setdefault("model_usage", {})
    day = now.date().isoformat()
    providers = rows.setdefault(day, {}).setdefault(task, {})
    row = providers.setdefault(str(provider or "未知")[:120], {"calls": 0, "reported": 0,
                                                               "input": 0, "output": 0, "cached": 0})
    row["calls"] += 1
    if reported:
        row["reported"] += 1
        row["input"] += values["input"]
        row["output"] += values["output"]
        row["cached"] += min(values["input"], cached) if type(cached) is int and cached > 0 else 0
    for key in sorted(rows)[:-45]:
        rows.pop(key)


def statistics(profile, settings, now):
    history = profile.get("model_usage", {})
    first = (now.date() - timedelta(days=6)).isoformat()
    days = [(now.date() - timedelta(days=i)).isoformat() for i in range(6, -1, -1)]
    usage = [{"day": day, "task": task, "provider": provider, **row}
             for day in days for task, providers in history.get(day, {}).items()
             for provider, row in providers.items()]
    contacts = profile.get("proactive_receipts", [])
    audit_rows = [row for row in profile.get("proactive_audit", []) if row["day"] >= first and not legacy_wait(row)]
    count, multiplier, paused = unanswered(profile, settings)
    return {
        "days": days, "usage": usage, "audit": list(reversed(audit_rows[-200:])),
        "contacts": [{"day": day, "sent": sum(row.get("day") == day and row.get("status") in CONFIRMED for row in contacts),
                      "uncertain": sum(row.get("day") == day and row.get("status") in {"unconfirmed", "reserved"} for row in contacts),
                      "blocked": sum(row["day"] == day and row["status"] in {"blocked", "deferred"} for row in audit_rows)}
                     for day in days],
        "unanswered": count, "multiplier": round(multiplier, 2), "paused": paused,
        "waiting": motive_waiting(profile, now) if settings.get("persona_motive") else False,
    }
