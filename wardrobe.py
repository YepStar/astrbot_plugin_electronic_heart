"""Persona-scoped outfit selection and image catalogue input."""
from __future__ import annotations

import json
import re


def records(value):
    parsed = json.loads(value or "[]")
    if not isinstance(parsed, list) or len(parsed) > 180 or any(not isinstance(row, dict) for row in parsed):
        raise ValueError("衣柜和参考图库须为不超过 180 项的 JSON 列表")
    return parsed


def asset_map(value):
    parsed = json.loads(value or "{}")
    if not isinstance(parsed, dict) or len(parsed) > 2500:
        raise ValueError("衣柜素材索引须为 JSON 对象")
    if any(not isinstance(path, str) or len(path) > 300 for path in parsed.values()):
        raise ValueError("衣柜素材索引路径无效")
    return parsed


def choose_outfit(settings, scene, weather, legacy, day):
    items = {row.get("id"): row for row in records(settings.get("wardrobe_items")) if row.get("id") and not row.get("intimate")}
    outfits = records(settings.get("wardrobe_outfits"))
    available = [row for row in outfits if row.get("id") and row.get("name") and not row.get("intimate")]
    preferred = legacy.get("dialogue_outfit_override") or {}
    preferred_id = preferred.get("wardrobe_outfit_id") if preferred.get("date") == day else ""
    context = scene + (" 防雨 雨天 外套" if weather and weather.get("wet_now") else "")
    if weather and weather.get("temperature", 50) <= 12:
        context += " 保暖 外套 长袖"
    words = re.findall(r"[\u4e00-\u9fff]{2,}|[A-Za-z0-9]+", context.casefold())
    terms = {term for word in words for term in (word, *(word[i:i+2] for i in range(len(word)-1)))}
    def score(row):
        combined = " ".join(str(row.get(k, "")) for k in ("name", "style"))
        return (row.get("id") == preferred_id, sum(term in combined.casefold() for term in terms))
    selected = max(available, key=score, default=None)
    lines = []
    assets = []
    if settings.get("wardrobe_tendency"):
        lines.append("已有穿衣偏好：" + settings["wardrobe_tendency"][:300])
    if selected:
        assets.extend(selected.get("asset_ids") or [])
        lines.append("可用搭配：" + str(selected["name"])[:80] + " " + str(selected.get("style") or "")[:240])
        for reference in selected.get("items") or []:
            key = reference.get("item_id") or reference.get("id") if isinstance(reference, dict) else reference
            if isinstance(key, str) and key in items:
                row = items[key]
                assets.extend(row.get("asset_ids") or [])
                lines.append(str(row.get("name") or "")[:60] + " " + str(row.get("description") or "")[:120])
    manifest = asset_map(settings.get("wardrobe_asset_map"))
    images = dict.fromkeys(manifest[asset] for asset in assets if isinstance(asset, str) and asset in manifest)
    return "；".join(lines[:8]), list(images)[:2]
