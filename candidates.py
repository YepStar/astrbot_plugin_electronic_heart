"""Scoped proactive sources. Plans and archived facts carry different status."""
from __future__ import annotations

from datetime import datetime, timedelta

from .continuity import similar
from .meals import meal_candidate
from .memo import notes

ORDER = {"creative": 2, "reminder": 4, "activity": 3, "meal_care": 3, "open_loop": 2, "diary": 1, "story": 1, "schedule": 0}


def _future_timestamp(value, now):
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return (stamp if stamp.tzinfo else stamp.replace(tzinfo=now.tzinfo)).timestamp()
        except ValueError:
            return 0
    return 0


def propose(profile, now, settings):
    today = now.date().isoformat()
    rows = []
    for record in reversed(profile.get("activities", [])):
        if record.get("shareable") and record.get("ended_at", "").startswith(today):
            rows.append({**record, "candidate_kind": "activity", "status": "活动确有完成回执"})
    if settings.get("meal_care") and (meal := meal_candidate(profile, now)):
        rows.append(meal)
    if settings.get("schedule_candidate", True):
        scene = profile.get("scene_timeline", {}).get("current")
        if scene and scene["key"][:2] == [today, "planned"]:
            rows.append({"source": "schedule", "id": scene["key"][2], "candidate_kind": "schedule",
                         "title": scene["title"], "status": "只是计划，可以说打算做什么"})
    story = profile.get("companionship", {}).get("story", {})
    if settings.get("story_candidate") and story.get("date") == today and story.get("share_seed"):
        rows.append({"source": "story", "id": today, "candidate_kind": "story",
                     "title": story["share_seed"], "status": "虚构生活剧情里的可分享计划，尚未发生"})
    archives = profile.get("legacy_archive", {})
    if settings.get("diary_candidate", True):
        for diary in reversed(archives.get("bot_diaries", [])):
            # Only the separately authored share seed may become a candidate.
            date = diary.get("date")
            if date in {today, (now.date() - timedelta(days=1)).isoformat()} and diary.get("share_seed"):
                seed = diary.get("share_seed")
                if not isinstance(seed, str):
                    continue
                rows.append({"source": "diary", "id": date, "candidate_kind": "diary",
                             "title": seed[:180], "status": f"{date} 日记中已单独登记的可分享片段"})
    for fragment in profile.get("creative_share", {}).get("offers", []):
        if 0 <= now.timestamp() - fragment["at"] <= 24 * 3600:
            rows.append({"source": "creative", "id": fragment["id"], "candidate_kind": "creative",
                         "title": fragment["title"], "excerpt": fragment["excerpt"],
                         "status": "创作扩展已保存的作品原文，内容属于虚构创作"})
    if settings.get("open_loop_candidate", True):
        owner = profile.get("user_archive", {}).get("owner", {})
        for item in [*owner.get("open_loops", [])[-15:], *profile.get("open_loops", [])[-15:]]:
            if not isinstance(item, dict) or item.get("status") not in {"open", "pending"}:
                continue
            text = item.get("summary") or item.get("topic")
            stamp = _future_timestamp(item.get("updated_at") or item.get("created_at"), now)
            if isinstance(text, str) and text and 0 <= now.timestamp() - stamp <= 7 * 86400:
                rows.append({"source": "open_loop", "id": str(item.get("id") or text[:80]),
                             "candidate_kind": "open_loop", "title": text[:180],
                             "status": "对话中未完的事；须与近期对话核对"})
    if settings.get("reminder_candidate", True):
        for note in notes(profile):
            reminder_id, title = note.get("id"), note.get("title") or note.get("content", "")[:60]
            due = _future_timestamp(note.get("due_at"), now)
            if (isinstance(title, str) and title.strip() and reminder_id and due and note.get("remind_enabled")
                    and note.get("status") not in {"cancelled", "completed", "done"}
                    and note.get("last_reminder_offer_at") != due
                    and 0 <= now.timestamp() - due):
                rows.append({"source": "reminder", "id": f"{reminder_id}:{due}", "candidate_kind": "reminder",
                             "title": title[:180], "note_id": reminder_id, "due_at": due,
                             "status": "明确设置了提醒且已到期"})
    return sorted(rows, key=lambda row: -ORDER[row["candidate_kind"]])


def recent_duplicate(title, receipts, now):
    return any(item.get("title") and now.timestamp() - item.get("started_at", 0) <= 48 * 3600
               and similar(title, item["title"]) for item in receipts)
