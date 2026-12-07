"""Resolve dated schedule occurrences against actual activity evidence."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, time, timedelta

from .emotion import BEIJING


def occurrences(slots, first_day, last_day):
    for delta in range((last_day - first_day).days + 1):
        day = first_day + timedelta(days=delta)
        for slot in slots:
            if slot.get("date") not in ("", None, day.isoformat()):
                continue
            start = datetime.combine(day, time.fromisoformat(slot["start"]), BEIJING)
            end = datetime.combine(day, time.fromisoformat(slot["end"]), BEIJING)
            if end <= start:
                end += timedelta(days=1)
            identity = [day.isoformat(), *(slot[key] for key in ("id", "title", "kind", "start", "end", "fixed"))]
            ref = hashlib.sha256(json.dumps(identity, ensure_ascii=False).encode()).hexdigest()[:24]
            yield {"slot": slot, "day": day.isoformat(), "ref": ref, "start": start.timestamp(), "end": end.timestamp()}


def titles(value):
    return re.sub(r"[\W_]+", "", value.casefold())


def timestamp(value):
    try:
        return datetime.fromisoformat(value).timestamp()
    except (TypeError, ValueError):
        return 0.0


def reconcile(slots, activities, now, *, days=1, target_day=None):
    today = target_day or now.date()
    agenda = list(occurrences(slots, today - timedelta(days=days), today))
    instant = now.timestamp()
    by_ref = {item["ref"]: [] for item in agenda}
    unmatched = []
    for activity in activities:
        start = timestamp(activity.get("started_at"))
        end = timestamp(activity.get("ended_at"))
        if not start or start > instant or (end or instant) < agenda_start(today, days):
            continue
        outcome = activity.get("outcome")
        if outcome in {"failed", "empty", "interrupted"} and not activity.get("observed_count"):
            unmatched.append(activity)
            continue
        ref = activity.get("agenda_ref")
        matches = []
        for item in agenda:
            if end and (end <= item["start"] or start >= item["end"]):
                continue
            if not end and (instant < item["start"] or start >= item["end"]):
                continue
            slot = item["slot"]
            voice_music = activity.get("kind") == "music" and slot["kind"] == "routine"
            if (slot["kind"] == activity.get("kind") or voice_music) and (
                (ref and ref == item["ref"]) or
                (not ref and activity.get("source") != "conversation"
                 and titles(slot["title"]) == titles(activity.get("title", "")))
            ):
                matches.append(item)
        if len(matches) == 1:
            by_ref[matches[0]["ref"]].append(activity)
        else:
            unmatched.append(activity)
    rows = []
    for item in agenda:
        evidence = by_ref[item["ref"]]
        active = any(not row.get("ended_at") and instant - timestamp(row.get("updated_at")) <= 14400 for row in evidence)
        intervals = sorted((max(item["start"], timestamp(row["started_at"])),
                            min(item["end"], timestamp(row["ended_at"])))
                           for row in evidence if row.get("ended_at"))
        cursor, covered = item["start"], 0
        for left, right in intervals:
            covered += max(0, right - max(cursor, left))
            cursor = max(cursor, right)
        ratio = covered / (item["end"] - item["start"])
        confirmed = any(row.get("agenda_ref") == item["ref"] and row.get("outcome") == "completed"
                        and row.get("observed_count", 0) > 0 and row.get("ended_at") for row in evidence)
        if confirmed or (ratio >= .95 and any(row.get("outcome") not in {"failed", "empty", "interrupted"} for row in evidence)):
            status = "completed"
        elif active:
            status = "in_progress"
        elif intervals:
            status = "partial"
        elif instant >= item["end"]:
            status = "unconfirmed"
        else:
            status = "planned"
        rows.append({**item, "status": status, "coverage": round(ratio * 100),
                     "evidence": [{"source": row["source"], "title": row["title"],
                                   "outcome": row.get("outcome"), "observed_count": row.get("observed_count")}
                                  for row in evidence]})
    return rows, unmatched


def agenda_start(day, lookback):
    return datetime.combine(day - timedelta(days=lookback), time.min, BEIJING).timestamp()


def coordination(slots, start, end):
    first = datetime.fromtimestamp(start, BEIJING).date() - timedelta(days=1)
    last = datetime.fromtimestamp(end, BEIJING).date()
    windows, rest = [], []
    for item in occurrences(slots, first, last):
        if item["start"] >= end or item["end"] <= start:
            continue
        window = {key: item[key] for key in ("start", "end", "ref")}
        if item["slot"]["kind"] == "browse":
            windows.append(window)
        elif item["slot"]["kind"] == "rest" and item["slot"]["fixed"]:
            rest.append(window)
    return {"windows": windows, "rest": rest}


def snapshot_day(profile, slots, day):
    key = day.isoformat()
    relevant = [{**slot, "date": key} for slot in slots if slot.get("date") in ("", None, key)]
    saved = profile.get("agenda_days", {})
    if saved.get(key) == relevant:
        return False
    profile["agenda_days"] = dict(sorted({**saved, key: relevant}.items())[-14:])
    return True
