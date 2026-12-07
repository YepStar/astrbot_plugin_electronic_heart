"""Prepare an explicit, local migration bundle from an AI Companion backup."""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

from .legacy_data import life_data, supplement_companionship, user_data
from .life import validate_plan
from .migrate_assets import copy_references, copy_wardrobe
from .profiles import clean_settings

WORLD_FIELDS = (
    ("character", "schedule_persona_prompt"),
    ("world", "schedule_worldview_prompt"),
    ("owner", "roleplay_user_profile_prompt"),
    ("adaptation", "worldview_adaptation_prompt"),
)
ARCHIVE_KEYS = (
    "daily_plan_history", "daily_state", "observed_activities", "bot_diaries",
    "daily_review_reports", "detail_enhanced_segments", "memo_notes",
    "daily_story_plan_history", "expression_voice_profile", "daily_review_active_guidance",
)


def identity_for(records, owner, origin):
    links = records.get("unified_person", {}).get("identity_links", {})
    subject = origin.rsplit(":", 1)[-1]
    matching = [
        row for row in links.values()
        if row.get("person_id") and row.get("status") == "active"
        and row.get("identity", {}).get("platform_subject_id") == subject
        and row["identity"].get("subject_namespace") in {"aiocqhttp:user", "onebot:user", "qq:user"}
    ]
    exact = [
        row for row in matching
        if row["identity"].get("adapter_instance_id") == owner.get("identity_adapter_instance_id")
        and row["identity"].get("bot_account_id") == owner.get("identity_bot_id")
    ]
    # Legacy snapshots and canonical links can name the same OneBot adapter
    # differently. Use the QQ subject only when it maps to a unique person.
    candidates = {row["person_id"] for row in (exact or matching)}
    return next(iter(candidates)) if len(candidates) == 1 else None


def relationship_account(path, person_id):
    if not person_id:
        raise ValueError("无法将旧关系数据库唯一匹配到该主要用户")
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        row = db.execute(
            "SELECT relationship_role, relationship_mode, stage_key, score, revision "
            "FROM relationship_accounts WHERE identity_id = ?",
            (person_id,),
        ).fetchone()
    if row is None or row["relationship_role"] != "owner":
        raise ValueError("在旧关系数据库中未找到该主要用户")
    return dict(row)


def continuity_settings(old):
    return {
        "dreams": bool(old.get("enable_humanized_states")),
        "yesterday": bool(old.get("enable_detail_enhancement")),
        "story": bool(old.get("enable_daily_plan") and old.get("enable_detail_enhancement")),
        "meals": bool(old.get("enable_humanized_states")),
        "diagnostic_review": bool(old.get("enable_daily_diary")),
        "semantic_review": bool(old.get("enable_passive_response_review")),
        "expression_learning": bool(old.get("enable_expression_learning")),
        "debounce": bool(old.get("enable_message_debounce")),
        "debounce_ms": round(old.get("text_message_debounce_seconds", 2.5) * 1000),
        "debounce_max_ms": round(old.get("text_message_debounce_max_wait_seconds", 8) * 1000),
        "debounce_limit": old.get("message_debounce_max_merge_messages", 6),
        "voice_translation": old.get("enable_tts_enhancement") is True and old.get("tts_foreign_text_mode") == "translation",
    }


def prepare(settings, records, persona_id, origin, database=None):
    users = records.get("users", {})
    matches = [user for user in users.values() if user.get("umo") == origin]
    if ":FriendMessage:" not in origin or len(matches) != 1 or matches[0].get("relationship_role") != "owner":
        raise ValueError("旧数据中需要唯一且明确匹配的主要用户私聊")
    owner = matches[0]
    basic = settings.get("basic_config", {})
    schedule_config = settings.get("life_schedule_config", {})
    merged = {**settings, **basic, **schedule_config}

    person_id = identity_for(records, owner, origin)
    account = relationship_account(database, person_id) if database else {}
    stage = account.get("stage_key") or owner.get("relationship_phase_key") or ""
    mode = account.get("relationship_mode") or owner.get("relationship_mode")
    if mode == "owner_exclusive":
        stage = "专属联结"
    if not stage:
        raise ValueError("请先确认旧数据中的关系阶段")
    prompts = owner.get("persona_relationship_prompts") or {}
    background = prompts.get(persona_id, "")
    if not isinstance(background, str):
        background = ""

    world = {new: str(merged.get(old) or "") for new, old in WORLD_FIELDS}
    sources = merged.get("roleplay_knowledge_source_ids") or []
    world["sources"] = "\n".join(str(source) for source in sources) if isinstance(sources, list) else sources
    old_plan = records.get("daily_plan") or {}
    plan = []
    for index, item in enumerate(old_plan.get("items") or []):
        if item.get("status") in {"cancelled", "canceled", "superseded", "completed"}:
            continue
        start, end = item.get("time"), item.get("end")
        title = item.get("title") or item.get("activity")
        day = item.get("date") or old_plan.get("date")
        if not (start and end and title and day):
            continue
        plan.append({
            "id": f"old-{index}", "title": str(title)[:150], "start": start, "end": end,
            "date": day, "kind": "routine",
            "fixed": item.get("commitment_level") in {"confirmed", "committed", "fixed"},
        })

    config = {
        "scope": {"enabled": False, "persona_id": persona_id, "owner_umo": origin},
        "relationship": {
            "stage": stage, "nickname": owner.get("nickname") or "",
            "background": background, "boundaries": owner.get("proactive_boundary_note") or "",
        },
        "life": {"schedule": json.dumps(validate_plan(plan), ensure_ascii=False)},
        "worldbook": world,
        "continuity": continuity_settings(merged),
        "cycle": {"enabled": False, "anchor": ""},
        "delivery": {"semantic_meme": bool(settings.get("experimental_motivation_config", {}).get(
            "reaction_expression_private_enabled", False
        ))},
    }
    media = config.setdefault("media", {})
    media["understand_images"] = bool(merged.get("forward_message_image_vision", False))
    media["include_forwarded"] = bool(merged.get("enable_forward_message_adaptation", False))
    media["selfie"] = bool(merged.get("enable_user_requested_photo_generation", False))
    wardrobe = settings.get("wardrobe_config", {})
    photo = settings.get("photo_action_config", {})
    media["wardrobe_tendency"] = wardrobe.get("wardrobe_tendency") or ""
    for key in ("wardrobe_items", "wardrobe_outfits"):
        media[key] = json.dumps(wardrobe.get(key) or [], ensure_ascii=False)
    media["reference_catalog"] = json.dumps(photo.get("photo_reference_catalog") or [], ensure_ascii=False)
    archive = {key: records[key] for key in ARCHIVE_KEYS if key in records}
    interaction = owner.get("current_interaction") or {}
    emotion = {"last_inbound": owner.get("last_private_activity_at") or 0}
    legacy = {
        "relationship": account,
        "interaction": interaction,
        "recent_topics": list(owner.get("recent_reply_topics") or [])[-20:],
        "emotion_events": list(owner.get("emotion_event_ledger") or [])[-30:],
    }
    day_records = {}
    for raw in records.get("bot_diaries", []):
        day = raw.get("date")
        if isinstance(day, str) and day:
            day_records[day] = {"date": day, "diary": raw.get("body") or raw.get("summary") or "", "review": ""}
    for raw in records.get("daily_review_reports", []):
        day = raw.get("date")
        if isinstance(day, str) and day:
            day_records.setdefault(day, {"date": day, "diary": ""})["review"] = raw.get("summary") or raw.get("headline") or ""
    user = user_data(owner, records.get("unified_person", {}).get("profiles", {}), person_id)
    life = life_data(records)
    state = {"version": 1, "profiles": {
        json.dumps([persona_id, origin], ensure_ascii=False): {
            "emotion": emotion, "legacy": legacy, "legacy_archive": archive,
            "day_records": dict(sorted(day_records.items())),
            "life_archive": life, "user_archive": user,
        },
    }}
    supplement_companionship(next(iter(state["profiles"].values())), records)
    settings_store = {"version": 1, "active": persona_id,
                      "personas": {persona_id: clean_settings(config, strict=False)}}
    return {"config": config, "archive": archive, "state": state, "personas": settings_store}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--config", type=Path, required=True)
    cli.add_argument("--data", type=Path, required=True)
    cli.add_argument("--persona", required=True)
    cli.add_argument("--origin", required=True)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--relationship-db", type=Path)
    cli.add_argument("--asset-source", type=Path, help="旧 AI 陪伴插件数据目录的备份")
    cli.add_argument("--assets-out", type=Path, help="待安装的新插件数据目录")

    cli.add_argument("--personas-out", type=Path, help="可选，生成新插件 personas.json（默认停用）")
    cli.add_argument("--state-out", type=Path, help="可选，单独写入可直接使用的新插件 state.json")
    args = cli.parse_args()
    settings = json.loads(args.config.read_text(encoding="utf-8-sig"))
    records = json.loads(args.data.read_text(encoding="utf-8-sig"))
    bundle = prepare(settings, records, args.persona, args.origin, args.relationship_db)
    if bool(args.asset_source) != bool(args.assets_out):
        cli.error("--asset-source 和 --assets-out 必须一起提供")
    if args.asset_source and args.assets_out:
        count, _ = copy_references(bundle, args.asset_source, args.assets_out, args.persona)
        wardrobe_count = copy_wardrobe(bundle, args.asset_source, args.assets_out, args.persona)
        print(f"已迁移 {count} 条参考图记录和 {wardrobe_count} 项衣柜素材")
    outputs = [(args.out, bundle)]
    if args.state_out:
        if args.state_out.resolve() == args.out.resolve():
            cli.error("迁移包与运行状态需使用不同的输出路径")
        outputs.append((args.state_out, bundle["state"]))
    if args.personas_out:
        outputs.append((args.personas_out, bundle["personas"]))
    paths = [path.resolve() for path, _ in outputs]
    if len(set(paths)) != len(paths) or any(path.exists() for path in paths):
        cli.error("输出路径必须各不相同且尚未存在")
    for path, value in outputs:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            json.dump(value, output, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
