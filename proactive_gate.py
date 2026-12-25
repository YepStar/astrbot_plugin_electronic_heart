"""Work out when a private contact is eligible without probing its candidates."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from .emotion import BEIJING
from .memo import scheduled_qq_due
from .operation_stats import last_contact_at, unanswered
from .proactive_motive import waiting as motive_waiting


@dataclass(frozen=True)
class ContactWait:
    reason: str
    retry_at: float | None = None


def ordinary_quiet(emotion):
    return emotion.get("mode") in {"angry", "afraid", "shut"} or emotion.get("activity_preference") == "quiet"


def within_window(when, start, end):
    if when.hour >= end:
        when += timedelta(days=1)
        return when.replace(hour=start, minute=0, second=0, microsecond=0)
    if when.hour < start:
        return when.replace(hour=start, minute=0, second=0, microsecond=0)
    return when


def contact_wait(profile, now, settings, lane):
    if not settings.get("enabled"):
        return ContactWait("主动私聊已关闭")
    start, end = settings.get("start_hour", 9), settings.get("end_hour", 22)
    if not 0 <= start < end <= 24:
        return ContactWait("请检查允许触达的起止时段")
    now = now.astimezone(BEIJING)
    instant = now.timestamp()
    inbound = (profile.get("emotion") or {}).get("last_inbound") or 0
    delivery = profile.get("proactive_delivery") or {}
    started = last_contact_at(profile)
    if delivery.get("status") == "delivered":
        return ContactWait("上一条已送达，等待归档")
    if lane == "reminder" and scheduled_qq_due(profile, now):
        retry = profile.get("proactive_retry", {}).get(lane, {})
        if retry.get("inbound") == inbound and retry.get("retry_at", 0) > instant:
            return ContactWait(retry["reason"], retry["retry_at"])
        return None
    count, multiplier, paused = unanswered(profile, settings) if lane == "ordinary" else (0, 1, False)
    if paused:
        return ContactWait(f"连续 {count} 次未回应，等待新消息")
    if lane != "reminder":
        if not inbound:
            return ContactWait("等待收到私聊消息")
        if started >= float(inbound) and (lane == "weather" or delivery.get("status") in {"reserved", "unconfirmed"}):
            return ContactWait("等待用户回应或确认上一条送达")

    deadlines = []
    opening = within_window(now, start, end).timestamp()
    if opening > instant:
        deadlines.append(ContactWait("当前不在允许触达的时段", opening))
    midnight = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    receipts = profile.get("proactive_receipts") or ([delivery] if delivery else [])
    if sum(row.get("day") == now.date().isoformat() for row in receipts) >= settings.get("daily_limit", 1):
        deadlines.append(ContactWait("已达到每日触达上限", midnight))
    gap = started + 60 * settings.get("minimum_gap", 180) * multiplier
    if started and gap > instant:
        deadlines.append(ContactWait("未回应降速中" if multiplier > 1 else "最短触达间隔未到", gap))
    if lane != "reminder":
        idle = float(inbound) + 60 * max(30, settings.get("idle_minutes", 90))
        if idle > instant:
            deadlines.append(ContactWait("私聊空闲期未到", idle))
    if lane == "ordinary" and settings.get("persona_motive") and motive_waiting(profile, now):
        deadlines.append(ContactWait("等待合适的时机", min(midnight, profile["proactive_motive"]["retry_at"])))
    retry = profile.get("proactive_retry", {}).get(lane, {})
    if retry.get("inbound") == inbound and retry.get("retry_at", 0) > instant:
        deadlines.append(ContactWait(retry["reason"], retry["retry_at"]))
    if deadlines:
        until = max(deadlines, key=lambda item: item.retry_at)
        earliest = datetime.fromtimestamp(until.retry_at, BEIJING)
        return ContactWait(until.reason, within_window(earliest, start, end).timestamp())


def contact_lanes(profile, now, settings, weather, *, quiet=False):
    active = []
    if settings.get("enabled"):
        if settings.get("reminder_candidate", True):
            active.append("reminder")
        active.append("ordinary")
    if weather.get("reminders") and weather.get("enabled"):
        active.append("weather")
    lanes = {lane: contact_wait(profile, now, {**settings, "enabled": True}, lane) for lane in active}
    if quiet and "ordinary" in lanes and lanes["ordinary"] is None:
        lanes["ordinary"] = ContactWait("当前心境偏向安静，暂缓普通主动")
    return lanes
