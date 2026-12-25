"""Private notes and Beijing-time recurrence for the active persona."""
from __future__ import annotations

from calendar import monthrange
from datetime import datetime, timedelta
import math
import re
from uuid import uuid4

from .emotion import BEIJING
from .temporal import spoken_clock

REPEATS = {"none", "daily", "weekly", "monthly", "yearly"}
REMOTE_LOCATION = re.compile(r"(?:在)?你(?:的)?[那这][里边儿](?:的|[，,、]\s*)?|^那[里边儿][，,、]?\s*")
REMINDER_CLOCK = re.compile(
    r"(?<![0-9A-Za-z:/])(?:(凌晨|清晨|早上|上午|中午|下午|傍晚|晚上|深夜)\s*)?"
    r"([01]?[0-9]|2[0-3])[:：]([0-5][0-9])(?![0-9A-Za-z:/])"
)
WAKEUP_REQUEST = re.compile(
    r"(?:那\s*)?(?:请\s*)?(?:你\s*)?(?:帮我\s*)?"
    r"(今天|今早|今晚|明天|明早|明晚|后天)\s*(凌晨|清晨|早上|上午|中午|下午|傍晚|晚上)?\s*"
    r"(\d{1,2}|[零一二两三四五六七八九十]{1,3})\s*(?:点(?:钟)?\s*(半|\d{1,2}\s*分)?|[:：]\s*(\d{2}))\s*"
    r"(?:记得\s*)?(?:(?:叫|喊|提醒)我起床|(?:叫|喊)醒我)[呀啊吧哦喔哈~～。！!？? ]*"
)
HOURS = "零 一 二 三 四 五 六 七 八 九 十 十一 十二 十三 十四 十五 十六 十七 十八 十九 二十 二十一 二十二 二十三".split()


def wakeup_due(text, now):
    match = WAKEUP_REQUEST.fullmatch(text.strip())
    if not match:
        return None
    day, part, raw_hour, named_minute, colon_minute = match.groups()
    raw_hour = raw_hour.replace("两", "二")
    hour = int(raw_hour) if raw_hour.isdecimal() else HOURS.index(raw_hour) if raw_hour in HOURS else -1
    minute = 30 if named_minute == "半" else int(colon_minute or (named_minute or "0").rstrip("分").strip())
    part = part or ("晚上" if day.endswith("晚") else "")
    if part in {"中午", "下午", "傍晚", "晚上"} and 1 <= hour <= 11:
        hour += 12
    if part in {"凌晨", "清晨", "早上", "上午"} and hour >= 12:
        raise ValueError("请确认是上午还是下午的时间。")
    if not 0 <= hour <= 23 or not 0 <= minute <= 59:
        raise ValueError("请告诉我有效的提醒时间。")
    offset = 2 if day == "后天" else int(day.startswith("明"))
    due = (now.astimezone(BEIJING) + timedelta(days=offset)).replace(hour=hour, minute=minute, second=0, microsecond=0)
    if due <= now:
        raise ValueError("这个时间已经过了，请告诉我新的提醒时间。")
    return due


def reminder_message(title, settings, *, wakeup=False):
    if wakeup:
        return "到点啦，起床咯。"
    if settings.get("cohabiting_reminders", True):
        title = REMOTE_LOCATION.sub("", title).strip()
    if settings.get("spoken_time", True):
        title = REMINDER_CLOCK.sub(
            lambda token: spoken_clock(int(token[2]), int(token[3]), token[1]), title,
        )
    title = title.strip()
    if not title:
        return "你之前记下的事，到时间啦。"
    ending = "" if title.endswith(("。", "！", "？", "!", "?", "～", "~")) else "。"
    return f"提醒你一下，{title}{ending}"


def notes(profile):
    saved = profile.get("memo_notes", profile.get("legacy_archive", {}).get("memo_notes", []))
    return sorted(saved, key=lambda row: (row.get("status") == "completed", not row.get("pinned"),
                                         row.get("due_at") or float("inf"), -row.get("updated_at", 0)))


def scheduled_qq_due(profile, now):
    receipts = profile.get("proactive_receipts") or [profile.get("proactive_delivery") or {}]
    sent = {row["source_key"][1] for row in receipts
            if len(row.get("source_key") or []) == 2 and row["source_key"][0] == "reminder"}
    return any(
        row.get("qq_request_id") and row.get("remind_enabled") and row.get("status") == "active"
        and 0 < row.get("due_at", 0) <= now.timestamp()
        and row.get("last_reminder_offer_at") != row["due_at"]
        and f"{row['id']}:{row['due_at']}" not in sent
        for row in notes(profile)
    )


def next_due(row, now):
    start = datetime.fromtimestamp(row["due_at"], BEIJING)
    target = datetime.fromtimestamp(now, BEIJING)
    repeat = row["repeat"]
    if repeat in {"daily", "weekly"}:
        period = timedelta(days=1 if repeat == "daily" else 7)
        return (start + period * max(1, (target - start) // period + 1)).timestamp()
    anchor_day = row.get("repeat_anchor_day") or start.day
    anchor_month = row.get("repeat_anchor_month") or start.month
    if repeat == "monthly":
        month_index = max(start.year * 12 + start.month, target.year * 12 + target.month - 1)
        while True:
            year, month = divmod(month_index, 12)
            month += 1
            candidate = start.replace(year=year, month=month, day=min(anchor_day, monthrange(year, month)[1]))
            if candidate > target:
                return candidate.timestamp()
            month_index += 1
    year = max(start.year + 1, target.year)
    candidate = start.replace(year=year, month=anchor_month, day=min(anchor_day, monthrange(year, anchor_month)[1]))
    if candidate <= target:
        year += 1
        candidate = candidate.replace(year=year, day=min(anchor_day, monthrange(year, anchor_month)[1]))
    return candidate.timestamp()


def change(profile, payload, now, *, qq_request_id=""):
    rows = [dict(row) for row in notes(profile)]
    action, note_id = payload.get("action"), payload.get("id")
    row = next((item for item in rows if item["id"] == note_id), None)
    if row is None and (note_id or action != "save"):
        raise ValueError("没有找到这张便签")
    if action == "save":
        title, content = payload.get("title", ""), payload.get("content", "")
        if not isinstance(title, str) or not isinstance(content, str):
            raise ValueError("标题和内容须为文字")
        title, content = title.strip(), content.strip()
        if not (title or content) or len(title) > 60 or len(content) > 800:
            raise ValueError("请填写标题或内容。标题最多 60 字，内容最多 800 字")
        due = payload.get("due_at", 0)
        repeat = payload.get("repeat", "none")
        if (type(due) not in (int, float) or not math.isfinite(due) or not 0 <= due < 4102444800
                or not isinstance(repeat, str) or repeat not in REPEATS or repeat != "none" and not due
                or payload.get("remind_enabled") is True and not due):
            raise ValueError("请为提醒或重复便签填写有效的到期时间")
        if row is None:
            if len(rows) >= 200:
                raise ValueError("便签最多 200 张")
            row = {"id": uuid4().hex, "status": "active", "created_at": now}
            if qq_request_id:
                row["qq_request_id"] = qq_request_id
            rows.append(row)
        if due and due != row.get("due_at"):
            date = datetime.fromtimestamp(due, BEIJING)
            row.update(repeat_anchor_day=date.day, repeat_anchor_month=date.month)
        row.update(title=title, content=content, due_at=due, repeat=repeat,
                   remind_enabled=payload.get("remind_enabled") is True)
    elif action == "delete":
        rows.remove(row)
    elif action in {"pin", "unpin"}:
        row["pinned"] = action == "pin"
    elif action == "reopen":
        row.update(status="active", completed_at=0)
    elif action == "complete":
        if row.get("status") != "completed":
            completed_previous = (row.get("last_reminder_offer_at", 0) > row.get("last_completed_at", 0)
                                  and now < (row.get("due_at") or 0))
            row["last_completed_at"] = now
            row["completion_count"] = row.get("completion_count", 0) + 1
            if row.get("repeat") in REPEATS - {"none"} and row.get("due_at"):
                if not completed_previous:
                    row["due_at"] = next_due(row, now)
            else:
                row.update(status="completed", completed_at=now)
    else:
        raise ValueError("不支持的便签操作")
    row["updated_at"] = now
    profile["memo_notes"] = rows
    return notes(profile)


def reminder_delivered(profile, source, now):
    if source.get("candidate_kind") != "reminder":
        return
    current = [dict(row) for row in notes(profile)]
    for row in current:
        if row["id"] == source.get("note_id") and row.get("due_at") == source.get("due_at"):
            row["last_reminder_offer_at"] = row["due_at"]
            if row.get("repeat") in REPEATS - {"none"}:
                row["due_at"] = next_due(row, now.timestamp())
            profile["memo_notes"] = current
            return
