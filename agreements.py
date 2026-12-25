"""Manage explicit agreements from this persona and its imported records."""
from __future__ import annotations

import hashlib
from datetime import datetime

from .emotion import BEIJING

STATUS = {"open": "open", "pending": "open", "completed": "completed", "done": "completed",
          "resolved": "completed", "closed": "completed", "cancelled": "cancelled", "canceled": "cancelled"}


def stamp(value):
    if type(value) in (float, int):
        return value
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value)
            return (parsed if parsed.tzinfo else parsed.replace(tzinfo=BEIJING)).timestamp()
        except ValueError:
            pass
    return 0


def entries(profile):
    imported = profile.get("user_archive", {}).get("owner", {}).get("open_loops", [])
    for source, rows in (("local", profile.get("open_loops", [])), ("imported", imported)):
        for index, row in enumerate(rows):
            if not isinstance(row, dict):
                continue
            topic = row.get("summary") or row.get("topic")
            status = row.get("status")
            if not isinstance(topic, str) or not topic.strip() or not isinstance(status, str) or status not in STATUS:
                continue
            original = row.get("id") or f"{row.get('created_at')}:{topic}"
            key = row.get("agreement_id") or hashlib.sha256(f"{source}:{original}".encode()).hexdigest()[:24]
            view = {"id": key, "topic": topic.strip(), "status": STATUS[status], "source": source,
                    "updated_at": stamp(row.get("updated_at") or row.get("created_at")),
                    "revision": row.get("agreement_revision", 0),
                    "previous_id": row.get("agreement_previous_id") or str(row.get("id") or topic[:80])}
            yield view, rows, index


def agreements(profile):
    return sorted((view for view, _, _ in entries(profile)),
                  key=lambda row: (row["status"] != "open", -row["updated_at"]))


def change_agreement(profile, change, now):
    for view, rows, index in entries(profile):
        if view["id"] == change.get("id"):
            break
    else:
        raise ValueError("没有找到这项约定")
    if type(change.get("revision")) is not int or change["revision"] != view["revision"]:
        raise ValueError("约定已更新，请刷新后重试")
    action = change.get("action")
    row = {**rows[index], "agreement_id": view["id"], "agreement_revision": view["revision"] + 1,
           "agreement_previous_id": view["previous_id"], "updated_at": now}
    if action == "edit":
        topic = change.get("topic")
        if not isinstance(topic, str) or not 3 <= len(topic.strip()) <= 180:
            raise ValueError("约定须为 3–180 字")
        row["summary" if row.get("summary") else "topic"] = topic.strip()
    elif action in ("complete", "cancel") and view["status"] == "open":
        row.update(status="completed" if action == "complete" else "cancelled", closed_at=now)
    elif action == "reopen" and view["status"] != "open":
        row.update(status="open", closed_at=0)
    else:
        raise ValueError("这项约定当前无法执行该操作")
    return rows, index, row


def agreement_hint(profile, now):
    rows = agreements(profile)
    active = [row["topic"][:130] for row in rows if row["status"] == "open"][:5]
    closed = [row for row in rows if row["status"] != "open" and 0 <= now - row["updated_at"] <= 7 * 86400][:3]
    parts = []
    if active:
        parts.append("当前仍待承接的约定，用户最新明确表达优先：" + "；".join(active))
    if closed:
        states = {"completed": "已完成", "cancelled": "已取消"}
        parts.append("管理面板已结案的约定，以此更新旧档案：" +
                     "；".join(f"{row['topic'][:130]}（{states[row['status']]}）" for row in closed))
    return "\n".join(parts)
