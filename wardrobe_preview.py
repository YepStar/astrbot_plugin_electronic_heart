"""Serve thumbnails from the active persona's registered wardrobe assets."""
from __future__ import annotations

import base64
from io import BytesIO
from pathlib import Path

from .wardrobe import asset_map, records

COLLECTIONS = {"items": "wardrobe_items", "outfits": "wardrobe_outfits", "references": "reference_catalog"}
SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}


def wardrobe_paths(settings, collection, row_id):
    if collection not in COLLECTIONS:
        return []
    row = next((entry for entry in records(settings.get(COLLECTIONS[collection]))
                if entry.get("id") == row_id), None)
    if row is None:
        return []
    if collection == "references":
        return [row.get("source", "")]
    keys = list(row.get("asset_ids") or [])
    if collection == "outfits":
        items = {item.get("id"): item for item in records(settings.get("wardrobe_items"))
                 if isinstance(item.get("id"), str)}
        for member in row.get("items") or []:
            identifier = member.get("item_id") or member.get("id") if isinstance(member, dict) else member
            if isinstance(identifier, str) and identifier in items:
                keys.extend(items[identifier].get("asset_ids") or [])
    index = asset_map(settings.get("wardrobe_asset_map"))
    return list(dict.fromkeys(index[key] for key in keys if isinstance(key, str) and key in index))


def wardrobe_thumbnail(root: Path, raw_path, size):
    from PIL import Image, ImageOps

    if not isinstance(raw_path, str) or not raw_path:
        return None
    path = root / raw_path
    try:
        resolved = path.resolve()
        if (not resolved.is_relative_to(root.resolve()) or resolved.suffix.lower() not in SUFFIXES
                or resolved.stat().st_size > 32 * 1024 * 1024):
            return None
        with Image.open(resolved) as picture:
            if picture.width * picture.height > 32_000_000:
                return None
            picture = ImageOps.exif_transpose(picture)
            picture.thumbnail((size, size), Image.Resampling.LANCZOS)
            buffer = BytesIO()
            picture.convert("RGB").save(buffer, format="WEBP", quality=84)
        return "data:image/webp;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")
    except (OSError, ValueError, RuntimeError, Image.DecompressionBombError):
        return None
