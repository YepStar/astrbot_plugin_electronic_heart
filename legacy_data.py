"""Pure projections from operator-supplied legacy data."""
from __future__ import annotations


def life_data(records):
    keys = (
        "daily_state", "detail_enhanced_day", "detail_enhanced_segments", "detail_enhanced_history",
        "observed_activities", "window_snapshots", "schedule_adjustments", "state_conditions",
        "calendar_events", "calendar_rules", "calendar_exceptions", "daily_plan_history",
        "persona_lifecycle", "dialogue_outfit_override", "daily_story_plan",
        "self_meal_log", "dream_fragments", "location_continuity", "daily_dream", "yesterday_conversation_summary",
    )
    return {key: records[key] for key in keys if key in records}


def user_data(owner, profiles, person_id):
    keys = (
        "nickname", "behavior_habits", "chronotype_profile", "expression_profile",
        "intent_profile", "open_loops", "memory_corrections", "companion_memory",
        "action_preferences", "bot_self_preferences", "current_interaction", "persona_relationship_prompts",
        "unified_profile_capabilities", "profile_origin", "relationship_role",
    )
    scoped_profile = profiles.get(person_id, {}) if person_id else {}
    return {"owner": {key: owner[key] for key in keys if key in owner}, "unified": scoped_profile}


def dated_life_context(data, day):
    """Only use today's descriptions as hints, not proof of the actor's current location."""
    if not data:
        return ""
    notes = []
    daily = data.get("daily_state") or {}
    if daily.get("date") == day:
        note = daily.get("note")
        if isinstance(note, str) and note.strip():
            notes.append("原有今日生活状态记录：" + note.strip()[:180])
        energy = daily.get("energy")
        if isinstance(energy, dict):
            value = energy.get("effective") or energy.get("value") or energy.get("level")
            if type(value) in {int, float}:
                notes.append(f"原有今日精力参考：{value}")
    if data.get("detail_enhanced_day") == day:
        segments = data.get("detail_enhanced_segments") or {}
        for slot in list(segments.values())[-3:]:
            if not isinstance(slot, dict):
                continue
            detail = slot.get("summary")
            if isinstance(detail, str) and detail.strip():
                notes.append("原有今日时段细化：" + detail.strip()[:160])
    if notes:
        notes.append("这些是旧日程和状态记录，当前活动、位置及身体状态以本轮可靠证据为准。")
    return "\n".join(notes)


def user_context(data):
    owner = data.get("owner", {})
    unified = data.get("unified", {})
    result = []
    for label, value in (("偏好的称呼", unified.get("preferred_address")),
                         ("对话风格偏好", unified.get("style"))):
        if isinstance(value, str) and value.strip():
            result.append(f"{label}：{value.strip()[:180]}")
    loops = [item for item in (owner.get("open_loops") or [])[-5:]
             if isinstance(item, dict) and item.get("status") in {"open", "pending"}]
    for item in loops:
        text = item.get("summary") or item.get("topic")
        if isinstance(text, str) and text.strip():
            result.append("旧档案中的未完话题：" + text[:130])
    if result:
        result.append("以上是此前的档案，用户最新明确表达优先。")
    return "\n".join(result)


def supplement_companionship(profile, records):
    """Add missing archive sections without replacing any live electronic-heart state."""
    life = profile.setdefault("life_archive", {})
    for key in ("daily_dream", "yesterday_conversation_summary", "self_meal_log", "dream_fragments", "daily_story_plan"):
        if key in records:
            life.setdefault(key, records[key])
    archive = profile.setdefault("legacy_archive", {})
    for key in ("daily_story_plan_history", "expression_voice_profile", "daily_review_active_guidance",
                "daily_review_reports", "memo_notes"):
        if key in records:
            archive.setdefault(key, records[key])
    current = profile.setdefault("companionship", {})
    dreams = life.get("daily_dream", {})
    if dreams.get("date") and dreams.get("content"):
        current.setdefault("dreams", {"date": dreams["date"], "dream": dreams["content"],
                                      "afterglow": dreams.get("afterglow", "")})
    yesterday = life.get("yesterday_conversation_summary", {})
    if yesterday.get("date") and yesterday.get("summary"):
        current.setdefault("yesterday", {key: yesterday[key] for key in ("date", "summary", "residues")
                                         if key in yesterday})
