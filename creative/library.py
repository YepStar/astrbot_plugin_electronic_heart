"""Persona-scoped creative library and its local AstrBot model adapter."""
from __future__ import annotations

import asyncio
import hashlib
import json
import shutil
import time
from copy import deepcopy
from datetime import datetime
from pathlib import Path

from .engine import CreativeMixin
from .helpers import _safe_float, _single_line
from ..activity import active_activity
from ..emotion import BEIJING
from ..life import choose_activity
from ..runtime import parse_object
from ..state import State
from ..wardrobe_preview import wardrobe_thumbnail


def scope_directory(root, persona, origin):
    key = json.dumps([persona, origin], ensure_ascii=False).encode()
    return root / "creative_assets" / hashlib.sha256(key).hexdigest()[:24]


def projects_in(data):
    return [row for row in data.get("creative_projects", []) if isinstance(row, dict) and row.get("id")]


class Writer(CreativeMixin):
    def __init__(self, library, data, options, persona, origin, generation):
        self.library = library
        self.data = deepcopy(data)
        self._data_lock = asyncio.Lock()
        self._creative_cover_generation_locks = {}
        self.host = library.host
        self.origin = origin
        self.generation = generation
        self.bot_name = persona
        self.data_dir = str(scope_directory(library.root, persona, origin))
        self.enable_creative_writing = options["enabled"]
        self.enable_creative_cover_generation = options["auto_cover"]
        self.enable_photo_text_action = callable(self.image_generator())
        self.creative_inspiration_probability = options["inspiration_percent"] / 100
        self.creative_direction_prompt = options["direction"]
        self.creative_max_active_projects = options["active_limit"]
        self.creative_chars_per_session = options["session_chars"]
        self.creative_provider_id = options["provider"]
        self.creative_outline_provider_id = options["outline_provider"] or self.creative_provider_id
        self.creative_review_provider_id = options["review_provider"] or self.creative_provider_id
        self.mai_style_provider_id = ""
        self.default_style = options["style"]
        self.schedule_persona_prompt = ""

    async def prepare(self):
        persona, data = await self.host.resolve_persona(self.origin, "aiocqhttp")
        if persona != self.bot_name or self.generation != self.host.generation:
            raise ValueError("创作人格与绑定私聊不一致")
        prompt = ((data.get("system_prompt") or data.get("prompt")) if isinstance(data, dict)
                  else getattr(data, "system_prompt", ""))
        self.schedule_persona_prompt = str(prompt or "")

    def _save_data_sync(self, **_):
        target = self.library.store.profile(self.bot_name, self.origin, create=True)
        previous = dict(target)
        target.clear()
        target.update(deepcopy(self.data))
        try:
            self.library.store.save()
        except Exception:
            target.clear()
            target.update(previous)
            raise

    @staticmethod
    def _extract_json_payload(text):
        try:
            return parse_object(text or "")
        except ValueError:
            return None

    @staticmethod
    def _task_provider(*values):
        return next((str(value).strip() for value in values if value and str(value).strip()), "")

    async def _llm_call(self, prompt, max_tokens=600, provider_id=None, *, task="creative", **_):
        try:
            provider = provider_id or await self.host.context.get_current_chat_provider_id(self.origin)
            if not provider or self.generation != self.host.generation:
                return None
            response = await asyncio.wait_for(self.host.context.llm_generate(
                chat_provider_id=provider, prompt=prompt, max_tokens=max_tokens,
            ), 45)
            await self.host.record_usage(self.generation, self.origin, task, provider, getattr(response, "usage", None))
            return str(getattr(response, "completion_text", "") or "").strip() or None
        except Exception as exc:
            self.host.log_runtime_failure(f"{task}: {type(exc).__name__}")
            return None

    def _get_default_persona_prompt(self):
        return self.schedule_persona_prompt

    def _bot_currently_idle_for_creative_writing(self):
        return True

    def _creative_has_pending_proactive_plan(self):
        return False

    async def _maybe_start_creative_project(self, *, idle_checked=False):
        now = time.time()
        if self.creative_inspiration_probability <= 0 or now - _safe_float(self.data.get("inspiration_attempt_at"), 0) < 3600:
            return False
        rows = self._creative_projects()
        if (sum(row.get("status") == "drafting" for row in rows) >= self.creative_max_active_projects
                or now - max((_safe_float(row.get("created_at"), 0) for row in rows), default=0) < 10 * 3600):
            return False
        self.data["inspiration_attempt_at"] = now
        self._save_data_sync()
        return await super()._maybe_start_creative_project(idle_checked=idle_checked)

    def _creative_inspiration_source(self):
        profile = self.host.store.profile(self.bot_name, self.origin) or {}
        dream = profile.get("companionship", {}).get("dreams", {}).get("dream")
        topic = self.creative_direction_prompt or dream or "从人格日常的一个具体场景出发，以一个物件或细节构思新故事"
        return {"source": "configured", "label": "角色创作方向", "text": _single_line(topic, 220)}

    async def _store_creative_cover_image(self, project_id, image_path):
        source = Path(str(image_path or ""))
        if source.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"} or not source.is_file():
            return ""
        folder = Path(self.data_dir) / "creative_covers"
        filename = hashlib.sha256(project_id.encode()).hexdigest()[:24] + source.suffix.lower()
        destination = folder / filename
        await asyncio.to_thread(folder.mkdir, parents=True, exist_ok=True)
        if source.resolve() != destination.resolve():
            await asyncio.to_thread(shutil.copy2, source, destination)
        return str(destination)

    def image_generator(self):
        star = self.host.context.get_registered_star("astrbot_plugin_image_companion")
        plugin = getattr(star, "star_cls", None) if getattr(star, "activated", False) else None
        return getattr(getattr(plugin, "extension_api", None), "generate_for_companion", None)

    async def _generate_photo_image(self, **request):
        generator = self.image_generator()
        if not callable(generator):
            return "封面", "", "未启用生图扩展"
        if self.generation != self.host.generation:
            return "封面", "", "当前人格已切换"
        result = await asyncio.wait_for(generator(self.host, request), 100)
        return result.get("backend", ""), result.get("image_path", ""), result.get("note", "")


class CreativeLibrary:
    def __init__(self, host, root):
        self.host = host
        self.root = root
        self.store = State(root / "creative.json")
        self.lock = asyncio.Lock()
        self.task = None

    def start(self):
        self.task = asyncio.create_task(self.run())

    async def stop(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None

    def options(self):
        return self.host.config.get("creative", {})

    def data(self, *, create=False):
        return self.store.profile(self.host.persona, self.host.origin, create=create)

    def providers(self):
        try:
            return sorted({p.meta().id for p in self.host.context.get_all_providers()})
        except (AttributeError, TypeError):
            return []

    def _project_view(self, row):
        keys = ("id", "title", "work_type", "status", "premise", "current_chars", "target_chars", "next_advance_at",
                "cover_generation_status")
        return {key: row.get(key) for key in keys}

    def cover_path(self, row):
        raw = row.get("cover_path")
        if not raw:
            return None
        boundary = scope_directory(self.root, self.host.persona, self.host.origin).resolve()
        path = Path(str(raw)).resolve()
        if path.is_relative_to(boundary) and path.is_file() and path.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}:
            return path
        return None

    async def view(self, project_id=None, *, cover=False):
        options = self.options()
        rows = projects_in(self.data() or {})
        projects = [{**self._project_view(row), "has_cover": bool(self.cover_path(row))} for row in reversed(rows)]
        result = {"projects": projects, "settings": options, "providers": self.providers(),
                  "busy": self.lock.locked(), "bound": bool(self.host.origin)}
        if project_id is None:
            return result
        row = next((row for row in rows if row["id"] == project_id), None)
        if row is None:
            raise ValueError("找不到这篇作品")
        selected = self._project_view(row)
        path = self.cover_path(row)
        if cover:
            return {"image": await asyncio.to_thread(wardrobe_thumbnail, path.parent, path.name, 520) if path else None}
        selected["has_cover"] = bool(path)
        selected["outline"] = list(row.get("outline") or [])[:30]
        selected["next_hint"] = row.get("next_hint") or ""
        selected["chapters"] = [{"text": str(chunk.get("text") or "")[:5000], "at": chunk.get("at")}
                                for chunk in row.get("draft_chunks", []) if isinstance(chunk, dict)][-40:]
        selected["cover_error"] = str(row.get("cover_generation_error") or "")[:200]
        result["selected"] = selected
        return result

    def fragments(self, now):
        options = self.options()
        probability = options.get("share_percent", 0) / 100 if options.get("enabled") else 0
        rows = []
        if probability <= 0:
            return 0.0, []
        if self.lock.locked():
            return None
        for project in projects_in(self.data() or {}):
            chunks = project.get("draft_chunks") or []
            if not chunks or not isinstance(chunks[-1], dict) or chunks[-1].get("manually_edited"):
                continue
            last = chunks[-1]
            stamped = _safe_float(last.get("at"), _safe_float(project.get("last_advanced_at"), 0))
            text = str(last.get("text") or "").strip()
            title = str(project.get("title") or "").strip()
            if not title or len(text) < 72 or not 0 <= now - stamped <= 86400:
                continue
            token = hashlib.sha256(f"{project['id']}:{stamped}:{text}".encode()).hexdigest()[:24]
            rows.append({"id": token, "title": title[:55], "excerpt": text[:155].rstrip(), "at": stamped})
        return probability, sorted(rows, key=lambda row: row["at"], reverse=True)

    def writer(self, data):
        h = self.host
        return Writer(self, data, self.options(), h.persona, h.origin, h.generation)

    async def mutate(self, action, value, **payload):
        if not self.options().get("enabled") or self.host.blocking_reason():
            raise ValueError("请启用此人格的创作功能，并保存主要私聊绑定")
        async with self.lock:
            writer = self.writer(self.data(create=True))
            await writer.prepare()
            rows = writer._creative_projects()
            if action == "create":
                if sum(row.get("status") == "drafting" for row in rows) >= writer.creative_max_active_projects:
                    raise ValueError("进行中的作品已达到上限")
                row = await writer._generate_creative_project(
                    {"source": "user", "label": "用户灵感", "text": value}, require_model=True)
                if not row:
                    raise ValueError("创作模型没有返回有效立项")
                rows.append(row)
                writer.data["creative_projects"] = rows
                writer._save_data_sync()
                value = row["id"]
            else:
                row = next((row for row in rows if row["id"] == value), None)
                if row is None:
                    raise ValueError("找不到这篇作品")
                if action == "advance":
                    if row.get("status") != "drafting":
                        raise ValueError("这篇作品已完成")
                    before = row.get("current_chars", 0)
                    await writer._maybe_advance_creative_projects(project_id=value)
                    if row.get("current_chars", 0) == before and row.get("status") == "drafting":
                        raise ValueError("新片段未通过复核，已保留原正文")
                elif action == "edit":
                    edit = await writer._apply_creative_manual_edit(
                        value, payload["field"], payload["text"], chunk_index=payload.get("chapter", -1))
                    if not edit.get("success"):
                        raise ValueError(edit.get("error") or "无法保存修改")
                elif action == "rebuild":
                    await writer._rebuild_creative_memory_from_project(value)
                elif action == "cover":
                    await writer._maybe_generate_creative_cover(value, force=True)
        return await self.view(value)

    async def run(self):
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.host.log_runtime_failure(f"creative: {type(exc).__name__}")
            await asyncio.sleep(60)

    async def tick(self):
        h = self.host
        options = self.options()
        if not options.get("enabled") or h.blocking_reason() or h.selection_lock.locked() or self.lock.locked():
            return
        generation = h.generation
        now = datetime.now(BEIJING)
        profile = h.store.profile(h.persona, h.origin) or {}
        emotion = profile.get("emotion") or {}
        inbound = _safe_float(emotion.get("last_inbound"), 0)
        if not inbound or now.timestamp() - inbound < options["idle_minutes"] * 60 or h.blocking_reason():
            return
        snapshot = h._snapshot(emotion)
        slot = choose_activity(h.runtime.slots(profile), now, snapshot["activity_preference"])
        actual = active_activity(profile, now)
        if (slot and slot["fixed"] and slot["kind"] == "rest") or (actual and actual["kind"] == "rest"):
            return
        existing = self.data() or {}
        if not options["inspiration_percent"] and not any(row.get("status") == "drafting" for row in projects_in(existing)):
            return
        async with self.lock:
            if generation != h.generation or h.selection_lock.locked():
                return
            writer = self.writer(self.data(create=True))
            await writer.prepare()
            await writer._maybe_advance_creative_projects()
