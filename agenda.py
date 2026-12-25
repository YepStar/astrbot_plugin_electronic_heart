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


def current_occurrence(slot, now):
    if not slot:
        return None
    instant = now.timestamp()
    return next((item for item in occurrences([slot], now.date() - timedelta(days=1), now.date())
                 if item["start"] <= instant < item["end"]), None)


def recent_simulations(profile, now):
    today = now.date()
    previous = today - timedelta(days=1)
    saved = profile.get("agenda_days", {})
    current = saved.get(today.isoformat(), profile.get("generated_plan", {}).get("slots", []))
    slots = [*saved.get(previous.isoformat(), []), *current]
    receipts = profile.get("agenda_simulation", {})
    instant = now.timestamp()
    results = []
    for item in occurrences(slots, previous, today):
        end = receipts.get(item["ref"], {}).get("ended_at", 0)
        if end and 0 <= instant - end <= 86400:
            results.append({"ref": item["ref"], "title": item["slot"]["title"], "ended_at": end})
    return sorted(results, key=lambda row: row["ended_at"], reverse=True)[:2]


def titles(value):
    return re.sub(r"[\W_]+", "", value.casefold())


def timestamp(value):
    try:
        return datetime.fromisoformat(value).timestamp()
    except (TypeError, ValueError):
        return 0.0


def advance_simulation(profile, chosen, now):
    """Record a generated slot only if the persona enters its virtual scene."""
    today = now.date()
    oldest = (today - timedelta(days=13)).isoformat()
    instant = now.timestamp()
    generated = profile.get("generated_plan", {}).get("slots", [])
    items = {item["ref"]: item for item in occurrences(generated, today - timedelta(days=1), today)}
    receipts = profile.get("agenda_simulation", {})
    updated = {}
    for ref, receipt in receipts.items():
        if receipt["day"] < oldest:
            continue
        if receipt.get("ended_at"):
            updated[ref] = receipt
        elif item := items.get(ref):
            updated[ref] = ({**receipt, "ended_at": item["end"]}
                            if item["end"] <= instant else receipt)
    if chosen in generated:
        for ref, item in items.items():
            if item["slot"] == chosen and item["start"] <= instant < item["end"]:
                updated.setdefault(ref, {"day": item["day"], "started_at": instant})
                break
    if updated == receipts:
        return False
    profile["agenda_simulation"] = updated
    return True


def reconcile(slots, activities, now, *, days=1, target_day=None, simulation=None):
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
        virtual = (simulation or {}).get(item["ref"])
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
        elif virtual:
            status = "simulated" if virtual.get("ended_at") else "simulating"
        elif instant >= item["end"]:
            status = "unconfirmed"
        else:
            status = "planned"
        rows.append({**item, "status": status, "coverage": round(ratio * 100), "simulation": virtual,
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
