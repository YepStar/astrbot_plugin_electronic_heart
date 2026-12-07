"""Copy explicitly configured legacy reference and wardrobe images."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from .wardrobe import records

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}
LEGACY_CONTAINER = Path("/AstrBot/data/plugin_data/astrbot_plugin_private_companion")


def _copy_image(origin, source_root, output_root, folder):
    path = Path(origin)
    try:
        relative = path.relative_to(LEGACY_CONTAINER) if path.is_absolute() else path
        path = (source_root / relative).resolve()
        if not path.is_relative_to(source_root.resolve()) or path.suffix.lower() not in IMAGE_SUFFIXES:
            return "", False
        with path.open("rb") as source:
            body = source.read(32 * 1024 * 1024 + 1)
    except (ValueError, OSError):
        return "", False
    if not body or len(body) > 32 * 1024 * 1024:
        return "", False
    name = hashlib.sha256(body).hexdigest() + path.suffix.lower()
    relative = folder / name
    dest = output_root / relative
    if dest.exists():
        return relative.as_posix(), False
    dest.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as output:
        output.write(body)
    return relative.as_posix(), True


def copy_references(bundle, source_root: Path, output_root: Path, persona):
    settings = bundle["personas"]["personas"][persona]["media"]
    catalog = records(settings["reference_catalog"])
    slug = hashlib.sha256(persona.encode()).hexdigest()[:16]
    folder = Path("reference_assets") / slug
    mapped = []
    count = 0
    for row in catalog:
        relative, copied = _copy_image(str(row.get("source") or ""), source_root, output_root, folder)
        if relative:
            mapped.append({**row, "source": relative})
            count += copied
    if catalog and not mapped:
        raise ValueError("未找到任何可从指定旧插件目录复制的参考图")
    settings["reference_catalog"] = json.dumps(mapped, ensure_ascii=False)
    bundle["config"]["media"]["reference_catalog"] = settings["reference_catalog"]
    return len(mapped), count


def copy_wardrobe(bundle, source_root: Path, output_root: Path, persona):
    index = source_root / "wardrobe_assets" / "index.json"
    if not index.is_file():
        return 0
    assets = json.loads(index.read_text(encoding="utf-8")).get("assets", {})
    if isinstance(assets, list):
        assets = {row["id"]: row for row in assets if isinstance(row, dict) and row.get("id")}
    slug = hashlib.sha256(persona.encode()).hexdigest()[:16]
    folder = Path("wardrobe_assets") / slug
    mapped = {}
    for key, row in assets.items():
        source = row.get("path")
        if not isinstance(source, str) or not source:
            continue
        relative, _ = _copy_image(source, source_root, output_root, folder)
        if not relative and not Path(source).is_absolute():
            relative, _ = _copy_image(str(Path("wardrobe_assets") / source), source_root, output_root, folder)
        if relative:
            mapped[key] = relative
    media = bundle["personas"]["personas"][persona]["media"]
    media["wardrobe_asset_map"] = json.dumps(mapped, ensure_ascii=False)
    bundle["config"]["media"]["wardrobe_asset_map"] = media["wardrobe_asset_map"]
    return len(mapped)
