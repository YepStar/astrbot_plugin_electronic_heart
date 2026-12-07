"""Per-persona settings storage. No user content or persona prompts live here by default."""
from __future__ import annotations

import copy
import json
import re
from datetime import date
from pathlib import Path

from .expression import LABELS
from .life import validate_plan
from .state import atomic_json
from .wardrobe import asset_map, records

SCHEMA = json.loads(Path(__file__).with_name("persona_schema.json").read_text(encoding="utf-8"))
SCHEMA["emotion"] = {"type": "object", "description": "允许出现的情绪与态度", "items": {
    label: {"type": "bool", "description": label, "default": True} for label in LABELS
}}
UMO = re.compile(r"[^:\s]+:FriendMessage:[^:\s]+")


def defaults():
    return {
        section: {key: copy.deepcopy(field["default"]) for key, field in group["items"].items()}
        for section, group in SCHEMA.items()
    }


def clean_settings(raw, *, strict=True):
    if not isinstance(raw, dict):
        raise ValueError("配置须为 JSON 对象")
    config = defaults()
    for section, values in raw.items():
        if section not in config:
            if strict:
                raise ValueError("未知配置分组")
            continue
        if not isinstance(values, dict):
            raise ValueError("配置分组须为对象")
        for key, value in values.items():
            field = SCHEMA[section]["items"].get(key)
            if field is None:
                if strict:
                    raise ValueError("未知配置项")
                continue
            kind = field["type"]
            expected = {"bool": bool, "int": int, "string": str, "text": str}[kind]
            length = 150_000 if section == "media" and key in {"wardrobe_items", "wardrobe_outfits", "reference_catalog", "wardrobe_asset_map"} else (
                60_000 if (section, key) == ("life", "schedule") else 8_000
            )
            if type(value) is not expected or isinstance(value, str) and len(value) > length:
                raise ValueError(f"{field['description']}的格式无效")
            if kind == "int" and not field.get("min", -100_000) <= value <= field.get("max", 100_000):
                raise ValueError(f"{field['description']}超出范围")
            config[section][key] = value
    continuity = config["continuity"]
    if continuity["debounce_max_ms"] < continuity["debounce_ms"]:
        raise ValueError("单批最长等待不能短于短消息等待间隔")
    scope = config["scope"]
    scope["owner_umo"] = scope["owner_umo"].strip()
    if scope["owner_umo"] and not UMO.fullmatch(scope["owner_umo"]):
        raise ValueError("主要用户会话 ID 格式无效")
    if scope["enabled"] and (not scope["owner_umo"] or not config["relationship"]["stage"].strip()):
        raise ValueError("启用前请填写主要用户会话 ID 和关系阶段")
    if config["cycle"]["enabled"]:
        date.fromisoformat(config["cycle"]["anchor"])
    weather = config["weather"]
    if weather["adcode"].strip() and not re.fullmatch(r"[0-9]{6}", weather["adcode"].strip()):
        raise ValueError("天气行政区划代码须为六位数字")
    if weather["enabled"] and not (weather["adcode"].strip() or weather["city"].strip()):
        if strict:
            raise ValueError("请填写国内天气城市或行政区划代码")
        # Earlier versions accepted coordinates alone. Keep that persona usable
        # until an operator replaces them with an explicit UAPI location.
        weather["enabled"] = False
    validate_plan(json.loads(config["life"]["schedule"] or "[]"))
    for key in ("wardrobe_items", "wardrobe_outfits", "reference_catalog"):
        records(config["media"][key])
    asset_map(config["media"]["wardrobe_asset_map"])
    return config


class Profiles:
    def __init__(self, path, legacy=None):
        self.path = path
        try:
            self.data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            self.data = {"version": 1, "active": "", "personas": {}}
            legacy = legacy or {}
            persona = legacy.get("scope", {}).get("persona_id")
            if persona and legacy.get("scope", {}).get("owner_umo"):
                self.save(persona, clean_settings(legacy, strict=False))
        if not isinstance(self.data, dict) or self.data.get("version") != 1 or not isinstance(self.data.get("personas"), dict):
            raise ValueError("不支持的人格配置存档版本")

    @property
    def active(self):
        return self.data.get("active", "")

    def get(self, persona):
        return clean_settings(self.data["personas"].get(persona, {}), strict=False)

    def select(self, persona):
        self._write({**self.data, "active": persona})

    def save(self, persona, settings):
        personas = {**self.data["personas"], persona: clean_settings(settings)}
        self._write({**self.data, "active": persona, "personas": personas})

    def _write(self, data):
        atomic_json(self.path, data)
        self.data = data
