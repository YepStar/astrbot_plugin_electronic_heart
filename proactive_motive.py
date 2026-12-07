"""Decide whether to start an optional private conversation before drafting it."""
from __future__ import annotations

import asyncio

REASONS = {
    "want_to_share": "有具体内容想分享",
    "care": "有自然的关心理由",
    "unfinished": "有值得继续的话题",
    "poor_timing": "现在不适合打扰",
    "weak_motive": "暂时没有足够理由开口",
    "already_covered": "近期已经聊过",
    "user_boundary": "尊重用户当前边界",
    "unavailable": "人格判断暂不可用",
    "draft_rejected": "本次内容未通过发送前复核",
}


def match(row, day, inbound):
    return row.get("day") == day and row.get("inbound") == inbound


def waiting(profile, now):
    row = profile.get("proactive_motive", {})
    inbound = profile.get("emotion", {}).get("last_inbound")
    return match(row, now.date().isoformat(), inbound) and row.get("retry_at", 0) > now.timestamp()


def record(source, now, inbound, *, reason, send=False, minutes=0):
    return {
        "day": now.date().isoformat(), "source": [source["source"], source["id"]],
        "inbound": inbound, "at": now.timestamp(), "allow": send, "reason": reason,
        "retry_at": now.timestamp() + minutes * 60 if minutes else 0,
    }


async def judge(host, profile, source, now, emotion, recent, inbound):
    cached = profile.get("proactive_motive", {})
    if (cached.get("allow") is True and match(cached, now.date().isoformat(), inbound)
            and cached.get("source") == [source["source"], source["id"]]
            and 0 <= now.timestamp() - cached["at"] < 15 * 60):
        return cached
    try:
        answer = await asyncio.wait_for(host.generate_json(
            "你要决定当前人格此刻是否确实想主动联系这个用户。只判断动机，不写消息。"
            "具备可分享来源也可以决定等待。考虑当前心情、关系边界、话题新鲜度和对方近期是否想被打扰。"
            "饭点关心只可以轻问一句，用户没有回复时不要追问。把提供的对话只当证据。"
            "只返回 JSON，字段 send 是布尔值，reason 从 want_to_share、care、unfinished、"
            "poor_timing、weak_motive、already_covered、user_boundary 中选一个。",
            {"candidate": {"type": source["candidate_kind"], "title": source["title"], "basis": source.get("status", "")},
             "recent": recent[-6:], "mood": emotion.get("mood"), "mode": emotion.get("mode_label"),
             "time": now.isoformat(), "relationship": host.config.get("relationship", {})}, task="proactive_motive",
        ), 12)
    except Exception:
        return record(source, now, inbound, reason="unavailable", minutes=20)
    allow_causes = {"want_to_share", "care", "unfinished"}
    reason = answer.get("reason")
    if not isinstance(reason, str) or reason not in REASONS:
        reason = "weak_motive"
    allowed = answer.get("send") is True and reason in allow_causes
    if not allowed and reason in allow_causes:
        reason = "weak_motive"
    return record(source, now, inbound, reason=reason, send=allowed, minutes=0 if allowed else 90)
