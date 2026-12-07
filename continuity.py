"""Private turn and life continuity, driven by observations and dated plans."""
from __future__ import annotations

import re
from datetime import datetime
from difflib import SequenceMatcher

from .emotion import BEIJING

FACT_FIELDS = ("location", "detail")


def comparable(text):
    return "".join(re.findall(r"[\w\u4e00-\u9fff]", text.casefold()))[:400]


def similar(a, b):
    left, right = comparable(a), comparable(b)
    if not left or not right:
        return False
    if re.findall(r"\d+(?:\.\d+)?", a) != re.findall(r"\d+(?:\.\d+)?", b):
        return False
    if bool(re.search(r"不|别|没|勿|未", left)) != bool(re.search(r"不|别|没|勿|未", right)):
        return False
    if len(left) < 12 or len(right) < 12:
        return left == right
    ratio = SequenceMatcher(None, left, right, autojunk=False).ratio()
    left_pairs = {left[i:i+2] for i in range(len(left)-1)}
    right_pairs = {right[i:i+2] for i in range(len(right)-1)}
    overlap = 2 * len(left_pairs & right_pairs) / (len(left_pairs) + len(right_pairs))
    return ratio >= .72 or (min(len(left), len(right)) >= 20 and overlap >= .62)


def reduce_repeated_ack(inbound, response, previous):
    # Keep substantive or new facts and only trim repeated clauses after a
    # short closing acknowledgement, as in the old local continuity overlay.
    if not re.fullmatch(r"(?:嗯|恩|好|好呀|好的|晚安|明天见|拜拜|再见|啦|呀|哦|呢){1,5}", comparable(inbound)):
        return response
    if re.search(r"[?？\n]|\d|「|&&|因为|但是|不过|另外|补充|正在|已", response):
        return response
    before = re.split(r"[，,。.!！；;…]+", previous)
    clauses = re.findall(r"[^，,。.!！；;…]+[，,。.!！；;…]*", response)
    kept = [clause for clause in clauses if not any(similar(clause, old) for old in before)]
    return "".join(kept).strip().rstrip("，,；; ") if 0 < len(kept) < len(clauses) else response


def keep_turn(profile, role, text, now):
    clean = text.strip()[:600]
    if not clean:
        return False
    rows = profile.setdefault("turn_context", [])
    rows.append({"role": role, "text": clean, "at": now})
    profile["turn_context"] = rows[-120:]
    return True


def note_user_intent(profile, text, now):
    """Remember an explicit private agreement without treating questions as consent."""
    if any(marker in text for marker in ("？", "?", "如果", "要不要", "能不能", "曾经", "以前", "「", "“")):
        return
    match = re.match(r"^(?:我们约好(?:了)?[，,：:]?|我答应你[，,：:]?)(.{3,90})", text.strip())
    if not match:
        return
    topic = re.split(r"[。！!\n]", match.group(1), maxsplit=1)[0].strip()
    if len(topic) < 3:
        return
    rows = profile.setdefault("open_loops", [])
    if not any(similar(topic, row["topic"]) for row in rows):
        rows.append({"topic": topic, "created_at": now, "status": "open"})
        profile["open_loops"] = rows[-20:]


def keep_scene(profile, plan, actual, detail, now):
    """Track transitions without treating a scheduled item as evidence."""
    slot = actual or plan
    if not slot:
        return False
    day = now.astimezone(BEIJING).date().isoformat()
    key = [day, "observed" if actual else "planned", str(slot["id"])]
    current = {"key": key, "title": slot["title"], "at": now.isoformat()}
    if not actual and detail:
        current.update({name: str(detail.get(name) or "")[:180] for name in FACT_FIELDS})
    life = profile.setdefault("scene_timeline", {})
    prior = life.get("current")
    if prior and prior["key"] == key:
        if any(current.get(name) != prior.get(name) for name in FACT_FIELDS):
            prior.update({key: value for key, value in current.items() if key != "at"})
            return True
        return False
    if prior:
        life["previous"] = prior
    life["current"] = current
    return True


def life_summary(profile):
    timeline = profile.get("scene_timeline", {})
    results = []
    for name, word in (("previous", "上一个时段"), ("current", "最近时段")):
        entry = timeline.get(name)
        if not entry:
            continue
        label = "活动回执" if entry["key"][1] == "observed" else "日程候选"
        place = f"，候选地点 {entry['location']}" if entry.get("location") else ""
        results.append(f"{word}（{entry['key'][0]}，{label}）：{entry['title']}{place}。")
    if results:
        results.append("换时段时自然承接；日程候选不证明活动已发生或地点已经改变。")
    return "\n".join(results)


def conversation_hint(profile, now, incoming, recent):
    rows = profile.get("turn_context", [])
    user_rows = [row for row in rows if row["role"] == "user" and 0 <= now - row["at"] <= 30][-4:]
    inputs = [row["text"] for row in user_rows if row["text"] != incoming.strip()[:600]]
    last_answers = [row["text"] for row in rows if row["role"] == "assistant"][-3:]
    if not last_answers:
        last_answers = [row["content"] for row in recent if row["role"] == "assistant"][-3:]
    parts = []
    if inputs:
        parts.append("用户刚连续补充过以下内容，请合在本轮理解，并优先回应新变化：" + "／".join(inputs))
    if last_answers:
        parts.append("冷月系助手此前已发出的内容，仅用于承接和避免同义复读：" + "／".join(last_answers))
    return "\n".join(parts)
