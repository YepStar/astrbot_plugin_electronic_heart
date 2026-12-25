"""Keep learned expression drafts separate from the rules used in conversation."""
from __future__ import annotations

from copy import deepcopy

STYLES = ("句长", "称呼", "玩笑", "安慰", "收尾")
LIMIT = 180


def review_state(profile):
    if "expression_review" in profile:
        return deepcopy(profile["expression_review"])
    drafts = {}

    def import_rule(scene, value):
        if isinstance(value, str) and value.strip():
            drafts[scene] = {"preference": value.strip()[:LIMIT], "status": "pending", "source": "legacy"}

    learned = profile.get("companionship", {}).get("expression_learning", {})
    for row in learned.get("rules", []):
        if isinstance(row, dict) and row.get("scene") in STYLES:
            import_rule(row["scene"], row.get("preference"))
    user = profile.get("user_archive", {})
    legacy = user.get("owner", {}).get("expression_profile", {}).get("expression_rules", [])
    for i, row in enumerate(legacy[:3], 1):
        if isinstance(row, dict):
            import_rule(f"旧表达规则 {i}", row.get("instruction"))
    import_rule("旧对话风格", user.get("unified", {}).get("style"))
    return {"revision": 0, "drafts": drafts, "active": {}, "dismissed": {}}


def review_view(profile):
    review = review_state(profile)
    return {"revision": review["revision"], "drafts": review["drafts"], "active": review["active"],
            "scenes": list(dict.fromkeys((*STYLES, *review["drafts"], *review["active"])))}


def stage_learned(profile, rules, now):
    review = review_state(profile)
    changed = False
    for rule in rules:
        scene, text = rule["scene"], rule["preference"]
        draft = review["drafts"].get(scene, {})
        active = review["active"].get(scene, {})
        dismissed = review["dismissed"].get(scene, [])
        if draft.get("status") in {"pending", "approved"}:
            continue
        if text in (*dismissed, draft.get("preference"), active.get("preference")):
            continue
        review["drafts"][scene] = {"preference": text, "status": "pending", "source": "learned", "updated_at": now}
        changed = True
    if changed or "expression_review" not in profile:
        review["revision"] += 1
        profile["expression_review"] = review


def change_style(profile, change, now):
    review = review_state(profile)
    if type(change.get("revision")) is not int or change["revision"] != review["revision"]:
        raise ValueError("表达规则已更新，请刷新后重试")
    scene, action = change.get("scene"), change.get("action")
    drafts, active = review["drafts"], review["active"]
    if not isinstance(scene, str) or scene not in (*STYLES, *drafts, *active):
        raise ValueError("无效的表达场景")
    draft = drafts.get(scene, {})
    status = draft.get("status")
    if action == "edit":
        text = change.get("preference")
        if not isinstance(text, str) or not 1 <= len(text.strip()) <= LIMIT:
            raise ValueError(f"表达规则须为 1–{LIMIT} 字")
        drafts[scene] = {"preference": text.strip(), "status": "pending",
                         "source": draft.get("source", "manual"), "updated_at": now}
    elif action == "approve" and status == "pending":
        draft.update(status="approved", updated_at=now)
    elif action == "apply" and status == "approved":
        draft.update(status="applied", updated_at=now)
        active[scene] = dict(draft)
    elif action == "reject" and status in {"pending", "approved"}:
        draft.update(status="rejected", updated_at=now)
        review["dismissed"][scene] = [*review["dismissed"].get(scene, []), draft["preference"]][-10:]
    elif action == "withdraw" and scene in active:
        prior = active.pop(scene)
        review["dismissed"][scene] = [*review["dismissed"].get(scene, []), prior["preference"]][-10:]
        if status == "applied":
            draft.update(status="withdrawn", updated_at=now)
    else:
        raise ValueError("这条表达规则当前无法执行该操作")
    review["revision"] += 1
    return review


def style_hint(profile):
    active = profile.get("expression_review", {}).get("active", {})
    if active:
        rules = "；".join(f"{scene}：{row['preference']}" for scene, row in active.items())
        return "已审核应用的表达偏好，仅用于措辞，以用户本轮表达和关系边界为先：" + rules
    return ""
