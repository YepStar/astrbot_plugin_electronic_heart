"""Presentation data for the authenticated management panel."""
from datetime import timedelta

from .emotion import TICK_SECONDS
from .expression import EVENT_LABELS, LABELS, MOODS
from .fish_heart import doubt, thought_engine
from .fish_heart.rules import BASELINE, MODE_CN
from .proactive_motive import REASONS as MOTIVE_REASONS, match as motive_matches, waiting as motive_waiting
from .operation_stats import unanswered
from .runtime import selection

# Keep the order and legacy identifiers used by AI Companion imports.
RELATIONSHIPS = (
    ("deeply_distant", "极度疏离", "保持明确距离。必要交流简短、礼貌，尊重对方划定的边界。"),
    ("strongly_distant", "强烈疏离", "关系明显降温。先让对方有空间，以平静和中性的方式交流。"),
    ("distant", "疏离", "可以自然交谈，保留一些距离，称呼以中性和礼貌为主。"),
    ("acquaintance", "初识", "从友好地认识彼此开始，逐步了解对方的习惯、偏好与边界。"),
    ("familiar", "熟悉", "已有稳定往来，可以更轻松地接话，使用双方认可的昵称。"),
    ("close", "亲近", "可以自然地关心近况、聊共同经历，并尊重当下的相处节奏。"),
    ("intimate", "亲密", "已有信任和默契，可以更坦率地表达感情，依照双方已有的约定相处。"),
    ("deeply_bonded", "深度联结", "共同经历与相处方式已经稳定，表达以默契、信任与关怀为主。"),
    ("owner_exclusive", "专属联结", "面向绑定的主要用户。可以延续双方确认的专属称呼、背景与约定。"),
)
STAGES = [{"key": key, "label": label, "description": description} for key, label, description in RELATIONSHIPS]
STAGE_LABELS = {key: label for key, label, _ in RELATIONSHIPS}
MODE_LABELS = tuple(MODE_CN.values())
EXPRESSION_GROUPS = {
    "互动状态": MODE_LABELS,
    "心情": [name for name in dict.fromkeys(MOODS) if name not in MODE_LABELS],
    "表达与态度": [name for name in LABELS if name not in MODE_LABELS and name not in MOODS],
}
EVENT_NAMES = {
    **EVENT_LABELS, "user_msg": "日常聊天", "blame_mild": "轻度责怪",
    "blame_mid": "明显责怪", "blame_hard": "重度责怪", "apology": "道歉",
    "explain": "认真解释", "comfort": "安抚", "praise": "夸奖", "praise_soft": "含蓄夸奖",
    "goodnight": "互道晚安", "share": "分享近况", "request_help": "请求帮助",
    "thanks": "感谢", "affection": "亲昵互动", "miss": "表达想念", "playful": "轻松玩笑",
}


def panel_schedule(configured, generated, now, selected):
    today = now.date().isoformat()
    previous = (now.date() - timedelta(days=1)).isoformat()
    rows = []
    for slots, source in ((configured, "configured"), (generated, "generated")):
        for slot in slots:
            day = slot.get("date")
            overnight = slot["end"] < slot["start"]
            carry_current = overnight and now.strftime("%H:%M") < slot["end"]
            if overnight and day in {"", previous}:
                rows.append({**slot, "source": source, "carried": True, "current": carry_current and slot == selected})
            if day in {"", today}:
                rows.append({**slot, "source": source, "carried": False, "current": not carry_current and slot == selected})
    rows.sort(key=lambda row: (not row["carried"], row["start"], not row["fixed"]))
    return rows


def panel_emotion(profile, snapshot, now):
    state = profile.get("emotion") or {}
    stamp = now.timestamp()
    thoughts = []
    for thought in state.get("thoughts", []):
        if not thought.get("pending", True) or thought.get("expires", 0) <= stamp:
            continue
        meta = thought_engine.KIND_META.get(thought.get("kind"), {})
        thoughts.append({
            "label": meta.get("label", "念头"), "text": thought.get("text", ""),
            "hint": meta.get("hint", ""), "expires": thought["expires"],
        })
    rewards = [{
        "label": thought_engine.KIND_META.get(row.get("kind"), {}).get("label", "念头"),
        "text": row["mood"], "at": row.get("ts"),
    } for row in reversed(state.get("recent_rewards", [])) if row.get("mood")][:5]
    changes = [{
        **row, "reason": "、".join(dict.fromkeys(EVENT_NAMES.get(key, "互动") for key in row["events"])),
    } for row in reversed(state.get("panel_changes", []))][:12]
    blame = next((row for row in changes if row["deltas"].get("blame", 0) > 0), None)
    last_tick = state.get("last_tick", 0)
    next_decay = last_tick + (int((stamp - last_tick) // TICK_SECONDS) + 1) * TICK_SECONDS if last_tick else 0
    recent_doubt = doubt.prune_doubt_log(state.get("doubt_log"), now_ts=stamp)[-3:][::-1]
    agreements = [
        item for item in (*profile.get("open_loops", []), *profile.get("user_archive", {}).get("owner", {}).get("open_loops", []))
        if isinstance(item, dict) and item.get("status") in {"open", "pending"}
    ]
    return {
        "baseline": BASELINE,
        "metrics": {
            "attachment": snapshot["drives"]["attachment"],
            "intimacy": snapshot["drives"]["intimacy"],
            "expectation": round(state.get("expectation", 0), 1),
            "blame": round(state.get("blame_pressure", 0), 1),
            "doubt": round(state.get("doubt", 0), 1),
        },
        "doubt_reasons": [{"reason": row["why"], "at": row["ts"], "delta": row["d"]} for row in recent_doubt],
        "last_blame": blame,
        "next_decay": next_decay,
        "thoughts": thoughts, "recent_thoughts": rewards, "changes": changes,
        "agreements": list(dict.fromkeys(
            str(item.get("topic") or item.get("summary") or "").strip()[:180]
            for item in agreements if item.get("topic") or item.get("summary")
        ))[-8:][::-1],
        "recent_turns": list(reversed(profile.get("turn_context", [])[-10:])),
        "last_injection": profile.get("last_injection", 0),
    }


def panel_proactive(profile, settings, now):
    inbound = (profile.get("emotion") or {}).get("last_inbound", 0)
    receipt = profile.get("proactive_delivery") or {}
    started = receipt.get("started_at", 0)
    archived = receipt.get("status") in {"delivered", "archived"}
    receipts = profile.get("proactive_receipts") or ([receipt] if receipt else [])
    today = now.date().isoformat()
    used = sum(row.get("day") == today for row in receipts)
    idle_until = inbound + 60 * max(30, settings["idle_minutes"]) if inbound else 0
    count, multiplier, paused = unanswered(profile, settings)
    gap_until = started + 60 * settings["minimum_gap"] * multiplier if started else 0
    ready_at = max(idle_until, gap_until)
    source, reason = selection(profile, now, settings)
    if source:
        reason = "有待复核的选题"
    elif settings.get("persona_motive") and motive_waiting(profile, now):
        ready_at = max(ready_at, profile["proactive_motive"]["retry_at"])
    motive = profile.get("proactive_motive", {})
    motive_label = (MOTIVE_REASONS.get(motive.get("reason"), "")
                    if settings.get("persona_motive") and motive_matches(motive, today, inbound) else "")
    return {"used": used, "limit": settings["daily_limit"], "reason": reason, "motive": motive_label,
            "last": started, "ready_at": ready_at, "unanswered": count, "multiplier": round(multiplier, 2),
            "awaiting": paused or bool(inbound and started >= inbound and not archived
                                       and receipt.get("status") in {"reserved", "unconfirmed"})}
