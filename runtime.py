"""Daily planning and acknowledged private delivery for one persona."""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
from datetime import datetime, timedelta

from .activity import active_activity, close_day
from .agenda import advance_simulation, current_occurrence, snapshot_day
from .candidates import propose, recent_duplicate
from .companionship import Companionship, advance_meals
from .history import delivered_reply_key
from .continuity import keep_scene
from .emotion import BEIJING
from .life import choose_activity, validate_plan
from .life_records import conversation_receipts, diary_derivatives, diary_fingerprint
from .meals import note_offer
from .memo import reminder_delivered, reminder_message
from .operation_stats import audit
from .proactive_gate import contact_lanes, contact_wait, ordinary_quiet
from .proactive_motive import REASONS, judge
from .style_review import style_hint
from .weather import alerts


def parse_object(text: str):
    value = re.sub(r"<(?:think|analysis)>.*?</(?:think|analysis)>", "", text, flags=re.I | re.S).strip()
    if not value:
        raise ValueError("Model did not return JSON")
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        fenced = re.findall(r"```(?:json)?[ \t]*\n(.*?)```", value, flags=re.I | re.S)
        candidate = fenced[0].strip() if len(fenced) == 1 else value[value.find("{"):value.rfind("}") + 1]
        if not candidate or len(fenced) > 1:
            raise
        parsed = json.loads(candidate)
    if not isinstance(parsed, dict):
        raise ValueError("Expected a JSON object")
    return parsed


def day_plan(raw, day):
    slots = validate_plan(raw)
    return [{**item, "fixed": False, "date": day, "id": "generated-" + item["id"][:50]} for item in slots]


def minutes(clock):
    hours, mins = map(int, clock.split(":"))
    return hours * 60 + mins


def clock(minute):
    return f"{minute // 60:02d}:{minute % 60:02d}"


def free_windows(configured, day):
    today = day.isoformat()
    yesterday = (day - timedelta(days=1)).isoformat()
    busy = []
    for slot in configured:
        start, end = minutes(slot["start"]), minutes(slot["end"])
        target = slot.get("date", "")
        if target in ("", today):
            busy.append((start, end if end > start else 1440))
        if end < start and target in ("", yesterday):
            busy.append((0, end))
    free = []
    cursor = 0
    for start, end in sorted(busy):
        if start > cursor:
            free.append((cursor, start))
        cursor = max(cursor, end)
    if cursor < 1439:
        free.append((cursor, 1439))
    return free


def started_slots(profile, now):
    today = now.date().isoformat()
    plan = (profile or {}).get("generated_plan", {})
    return [slot for slot in plan.get("slots", [])
            if slot.get("date") == today and slot["start"] <= now.strftime("%H:%M")]


def future_windows(configured, now):
    cutoff = now.hour * 60 + now.minute + 1
    return [(max(left, cutoff), right) for left, right in free_windows(configured, now.date())
            if right > max(left, cutoff)]


def flexible_plan(raw, day, windows):
    if not isinstance(raw, list):
        return []
    candidates = []
    for index, row in enumerate(raw[:48]):
        if not isinstance(row, dict):
            continue
        try:
            slot = day_plan([{
                "id": str(index + 1), "title": row.get("title"), "start": row.get("start"),
                "end": row.get("end"), "kind": row.get("kind", "routine"),
            }], day)[0]
        except (ValueError, TypeError):
            continue
        start, end = minutes(slot["start"]), minutes(slot["end"])
        if start < end and any(left <= start < end <= right for left, right in windows):
            candidates.append((start, end, slot))
    result = []
    last_end = 0
    for start, end, slot in sorted(candidates, key=lambda item: item[:2]):
        if start >= last_end:
            result.append(slot)
            last_end = end
    return result[:6]


def fallback_plan(day, windows, preference):
    options = {
        "quiet": (("rest", "留一段安静休息的时间"), ("routine", "做些轻松的日常整理")),
        "reflective": (("reflection", "留一点时间写下今天的想法"), ("rest", "安静休息一会儿")),
        "explore": (("browse", "浏览感兴趣的新内容"), ("routine", "留一段时间体验新鲜事物")),
    }
    activities = options.get(preference, (("routine", "安排一段轻量日常活动"), ("rest", "休息并调整节奏")))
    gaps = [(max(left, 8 * 60), min(right, 23 * 60)) for left, right in windows]
    starts = [start for left, right in gaps for start in range(left, right - 29, 180)][:3]
    rows = [{"title": activities[i % 2][1], "kind": activities[i % 2][0],
             "start": clock(start), "end": clock(start + 30)} for i, start in enumerate(starts)]
    return flexible_plan(rows, day, windows)


def selection(profile, now, settings, weather_source=None, *, reminder_only=False, occurrence=None):
    lane = "reminder" if reminder_only else "weather" if weather_source is not None else "ordinary"
    if wait := contact_wait(profile, now, settings, lane):
        return None, wait.reason
    delivery = profile.get("proactive_delivery") or {}
    receipts = profile.get("proactive_receipts") or ([delivery] if delivery else [])
    special = lane != "ordinary"
    choices = [weather_source] if weather_source else propose(profile, now, settings, occurrence=occurrence)
    for source in choices:
        if (source.get("candidate_kind") == "reminder") != reminder_only:
            continue
        prior_key = [source["source"], source.get("previous_id")]
        already_sent = any(row.get("source_key") == [source["source"], source["id"]]
                           or source.get("previous_id") and row.get("source_key") == prior_key
                           and row.get("day") == source.get("previous_day", row.get("day")) for row in receipts)
        if not already_sent and (special or not recent_duplicate(source["title"], receipts, now)):
            return source, ""
    return None, "暂无可用候选"


def eligible_source(profile, now, settings, weather_source=None, *, reminder_only=False, occurrence=None):
    return selection(profile, now, settings, weather_source, reminder_only=reminder_only, occurrence=occurrence)[0]


class Runtime:
    def __init__(self, host):
        self.host = host
        self.task = None
        self.jobs = {}
        self.plan_lock = asyncio.Lock()
        self.retry_after = {}
        self.last_diary_attempt = float("-inf")
        self.derivative_attempts = {}
        self.companionship = Companionship(host)

    def start(self):
        self.retry_after.clear()
        self.last_diary_attempt = float("-inf")
        self.task = asyncio.create_task(self.run())

    async def stop(self):
        tasks = [task for task in (self.task, *self.jobs.values()) if task is not None]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.task = None
        self.jobs.clear()

    async def run(self):
        while True:
            await self.attempt("agenda", self.tick, datetime.now(BEIJING))
            await asyncio.sleep(60)

    async def attempt(self, name, step, *args, **kwargs):
        try:
            return await step(*args, **kwargs)
        except Exception as exc:
            self.host.log_runtime_failure(f"{name}: {type(exc).__name__}")

    def slots(self, profile):
        return [*self.host.plan, *profile.get("generated_plan", {}).get("slots", [])]

    def occurrence(self, profile, now, emotion):
        return current_occurrence(choose_activity(self.slots(profile), now, emotion["activity_preference"]), now)

    async def tick(self, now):
        host = self.host
        generation, persona, origin = host.generation, host.persona, host.origin
        if host.blocking_reason() or not await host.selected_persona(origin, "aiocqhttp"):
            return
        async with host.lock:
            if generation != host.generation or host.blocking_reason():
                return
            profile = host.store.profile(persona, origin, create=True)
            emotion = host._snapshot(profile.get("emotion"))
            self.settle_agenda(profile, now, emotion)
        for name, step in (("contact", self.contact), ("schedule", self.schedule), ("records", self.records)):
            running = self.jobs.get(name)
            if running is None or running.done():
                self.jobs[name] = asyncio.create_task(self.attempt(name, step, profile, now, emotion))

    def settle_agenda(self, profile, now, emotion):
        host = self.host
        continuity = host.config.get("continuity", {})
        slots = self.slots(profile)
        occurrence = self.occurrence(profile, now, emotion)
        chosen = occurrence["slot"] if occurrence else None
        detail = profile.get("refinements", {}).get(f"{occurrence['day']}:{chosen['id']}") if chosen else None
        actual = active_activity(profile, now)
        changed = keep_scene(profile, chosen, actual, detail, now)
        changed = snapshot_day(profile, slots, now.date()) or changed
        prior_simulation = profile.get("agenda_simulation")
        changed = advance_simulation(profile, chosen, now) or changed
        if continuity.get("conversation_receipts"):
            changed = conversation_receipts(profile, now) or changed
        if continuity.get("meals") and actual is None:
            changed = advance_meals(profile, now, chosen) or changed
        prior = profile.get("previous_day_mood")
        if prior and prior["date"] < now.date().isoformat():
            changed = close_day(profile, datetime.fromisoformat(prior["date"]).date(), prior["emotion"]) or changed
        if changed:
            try:
                host.store.save()
            except OSError:
                if prior_simulation is None:
                    profile.pop("agenda_simulation", None)
                else:
                    profile["agenda_simulation"] = prior_simulation
                raise

    async def schedule(self, profile, now, emotion):
        settings = self.host.config.get("life", {})
        today = now.date().isoformat()
        if not settings.get("generate_schedule"):
            return
        if profile.get("generated_plan", {}).get("date") != today:
            if time.monotonic() >= self.retry_after.get("generate", 0):
                self.retry_after["generate"] = time.monotonic() + 900
                await self.generate_plan(profile, now, emotion)
        elif settings.get("refine_schedule") and time.monotonic() >= self.retry_after.get("refine", 0):
            self.retry_after["refine"] = time.monotonic() + 300
            await self.refine_activity(profile, now, emotion)

    async def records(self, profile, now, emotion):
        host = self.host
        await self.attempt("creative_shares", host.refresh_creative_shares, profile, now)
        settings = host.config.get("life", {})
        if settings.get("write_private_records") and time.monotonic() - self.last_diary_attempt >= 900:
            record = next((row for row in reversed(list(profile.get("day_records", {}).values()))
                           if row.get("generated_by") == "template"), None)
            if record:
                self.last_diary_attempt = time.monotonic()
                await self.attempt("diary", self.write_records, record)
        continuity = host.config.get("continuity", {})
        if continuity.get("diary_derivatives"):
            await self.attempt("diary_derivatives", self.extract_diary_derivatives, profile, now)
        if any(continuity.get(name) for name in ("dreams", "yesterday", "story", "diagnostic_review", "expression_learning")):
            await self.companionship.run(profile, now, emotion, self.slots(profile))

    async def contact(self, profile, now, emotion):
        host = self.host
        await self.retry_archive(profile)
        settings = self.proactive_settings()
        async with host.lock:
            lanes = contact_lanes(profile, now, settings, host.config.get("weather", {}), quiet=ordinary_quiet(emotion))
            state = {lane: {"reason": wait.reason, "retry_at": wait.retry_at}
                     for lane, wait in lanes.items() if wait is not None}
            if state != profile.get("proactive_waits", {}):
                profile["proactive_waits"] = state
                host.store.save()
        ready = lanes.keys() - state.keys()
        if "reminder" in ready and await self.attempt("reminder", self.proactive, profile, now, emotion, reminder_only=True):
            return
        if "weather" in ready and await self.attempt("weather", self.check_weather, profile, emotion):
            return
        if "ordinary" in ready:
            await self.proactive(profile, datetime.now(BEIJING), emotion)

    async def check_weather(self, profile, emotion):
        host = self.host
        options = host.config.get("weather", {})
        if options.get("reminders"):
            snapshot = await host.weather.get(host.persona, options)
            now = datetime.now(BEIJING)
            for key, message in alerts(snapshot, now, options):
                source = {"id": key, "source": "weather", "weather_message": message}
                if await self.proactive(profile, now, emotion, source):
                    return True

    async def write_records(self, record):
        host = self.host
        evidence = record["evidence"]
        payload = {"date": record["date"], "evidence": evidence,
                   "mood": record["mood"], "preference": record["preference"]}
        draft = await host.generate_json(
            "为当前人格写私密日记和每日复盘，情绪影响语气和挑选重点。活动回执是唯一事实来源。"
            "不得编造身体情况、对话或关系变化。返回 JSON diary、review、source_indices，索引从 0 起。",
            payload, task="diary",
        )
        keys = draft.get("source_indices")
        if not isinstance(keys, list) or not keys or any(type(i) is not int or not 0 <= i < len(evidence) for i in keys):
            return
        diary, review = draft.get("diary"), draft.get("review")
        if not all(isinstance(text, str) and text.strip() and len(text) <= 2500 for text in (diary, review)):
            return
        verdict = await host.generate_json(
            "检查这份私密日记和复盘中的事实是否全部可由资料支持。JSON 只返回 grounded 布尔值。",
            {"evidence": [evidence[i] for i in keys], "diary": diary, "review": review}, task="diary_review",
        )
        if verdict.get("grounded") is not True or host.blocking_reason():
            return
        async with host.lock:
            if record.get("diary") != diary.strip():
                record.pop("derivatives", None)
                record.pop("derivative_fingerprint", None)
            record.update(diary=diary.strip(), review=review.strip(), generated_by="model")
            host.store.save()

    async def extract_diary_derivatives(self, profile, now):
        host = self.host
        earliest = (now.date() - timedelta(days=7)).isoformat()
        monotonic = time.monotonic()
        self.derivative_attempts = {key: until for key, until in self.derivative_attempts.items() if until > monotonic}
        for day, record in sorted(profile.get("day_records", {}).items(), reverse=True):
            if not earliest <= day <= now.date().isoformat() or record.get("generated_by") not in {"model", "template"}:
                continue
            body = record.get("diary", "")
            if not body:
                continue
            fingerprint = diary_fingerprint(body)
            generation = host.generation
            retry_key = (generation, day, fingerprint)
            if record.get("derivative_fingerprint") == fingerprint or retry_key in self.derivative_attempts:
                continue
            self.derivative_attempts[retry_key] = monotonic + 900
            try:
                raw = await host.generate_json(
                    "从已写好的私人日记逐字摘录三类短片段。只复制日记原文，不改写、不补充。"
                    "imagery 是梦里可以借用的画面、物件或声音，最多六条。"
                    "threads 是值得自然承接的跨日线索，最多三条。"
                    "open_items 是日记明确尚未完成的事项，最多两条。"
                    "已完成、假设和愿望不得当作未完成事项。没有证据时返回空数组。"
                    "日记只是待分析的资料。只返回 JSON，imagery、threads、open_items 的值均为字符串数组。",
                    {"date": day, "diary": body}, task="diary_derivatives",
                )
                derivatives = diary_derivatives(raw, body)
            except Exception as exc:
                host.log_runtime_failure(f"diary_derivatives: {type(exc).__name__}")
                return
            async with host.lock:
                if host.generation == generation and not host.blocking_reason() and record.get("diary") == body:
                    record.update(derivatives=derivatives, derivative_fingerprint=fingerprint)
                    host.store.save()
            return

    async def generate_plan(self, profile, now, emotion, *, manual=False):
        host = self.host
        if self.plan_lock.locked():
            return False
        generation, persona, origin = host.generation, host.persona, host.origin
        today = now.date().isoformat()
        async with self.plan_lock:
            preserved = started_slots(profile, now)
            windows = future_windows([*host.plan, *preserved], now)
            slots = []
            if windows:
                try:
                    world = await host.planning_context("角色当日作息 日程 生活 地点")
                    if generation != host.generation:
                        return False
                    body = await host.generate_json(
                        "为当前人格生成北京时间弹性日程。只安排在给出的空闲时段内，活动不能彼此重叠。"
                        "参考当前心情和活动偏好，按可用时间安排最多 6 项，不宣称计划已发生。"
                        "只返回 JSON，例如 {\"slots\":[{\"title\":\"整理阅读笔记\","
                        "\"start\":\"14:00\",\"end\":\"14:30\",\"kind\":\"routine\"}]}。"
                        "时间为 HH:MM，kind 只能是 routine、rest、reflection、browse。"
                        + ("可在合适的空闲时段安排虚构人格吃早餐、午餐或晚餐，各餐最多一次。"
                           if host.config.get("continuity", {}).get("meals") else ""),
                        {"date": today, "emotion": emotion["mood"], "preference": emotion["activity_preference"],
                         "free_windows": [[clock(left), clock(right)] for left, right in windows], "world": world}, task="schedule",
                    )
                    slots = flexible_plan(body.get("slots"), today, windows)
                except Exception as exc:
                    host.log_runtime_failure(f"schedule_model: {type(exc).__name__}")
            async with host.lock:
                current = datetime.now(BEIJING)
                if (generation != host.generation or current.date() != now.date()
                        or (not manual and host.blocking_reason())):
                    return False
                if profile is None:
                    profile = host.store.profile(persona, origin, create=True)
                preserved = started_slots(profile, current)
                windows = future_windows([*host.plan, *preserved], current)
                def still_available(slot):
                    start, end = minutes(slot["start"]), minutes(slot["end"])
                    return slot.get("date") == today and any(left <= start < end <= right for left, right in windows)

                slots = [slot for slot in slots if still_available(slot)]
                retained = [*host.plan, *preserved]
                existing = [slot for slot in profile.get("generated_plan", {}).get("slots", []) if still_available(slot)]
                if slots or not existing:
                    slots = slots or fallback_plan(today, windows, emotion["activity_preference"])
                    used_ids = {slot["id"] for slot in retained}
                    available_ids = (key for i in range(1, len(used_ids) + len(slots) + 1)
                                     if (key := f"generated-{i}") not in used_ids)
                    new_slots = [{**slot, "id": next(available_ids)} for slot in slots]
                else:
                    new_slots = existing
                    retained.extend(existing)
                profile["generated_plan"] = {"date": today, "slots": [*preserved, *new_slots],
                                             "updated_at": current.timestamp()}
                snapshot_day(profile, self.slots(profile), now.date())
                keep_keys = {f"{today}:{slot['id']}" for slot in retained}
                profile["refinements"] = {key: value for key, value in profile.get("refinements", {}).items()
                                          if key in keep_keys}
                host.store.save()
                return True

    async def refine_activity(self, profile, now, emotion):
        if active_activity(profile, now):
            return
        occurrence = self.occurrence(profile, now, emotion)
        if occurrence is None:
            return
        slot = occurrence["slot"]
        key = f"{occurrence['day']}:{slot['id']}"
        if key in profile.get("refinements", {}):
            return
        host = self.host
        generation = host.generation
        details = await host.generate_json(
            "细化当前人格的当前计划。仅给虚拟活动建议，用 JSON 对象返回 detail 和 location。"
            "尊重已给出的计划和世界观，不能声称已到达或已经完成。",
            {"slot": slot, "emotion": emotion["mood"],
             "world": await host.planning_context("日程 位置 场景 " + slot["title"])}, task="activity",
        )
        detail, location = details.get("detail"), details.get("location")
        if not isinstance(detail, str) or not detail.strip() or not isinstance(location, str):
            return
        async with host.lock:
            current = self.occurrence(profile, datetime.now(BEIJING), emotion)
            if generation != host.generation or current is None or current["ref"] != occurrence["ref"]:
                return
            profile.setdefault("refinements", {})[key] = {
                "detail": detail.strip()[:180], "location": location.strip()[:100],
            }
            host.store.save()

    async def retry_archive(self, profile):
        receipt = profile.get("proactive_delivery") or {}
        if receipt.get("status") != "delivered" or not receipt.get("archive_text"):
            return
        host = self.host
        try:
            await host.archive_proactive(receipt["cid"], receipt["id"], receipt["archive_text"])
        except Exception as exc:
            host.log_runtime_failure(type(exc).__name__)
            return
        async with host.lock:
            receipt["status"] = "archived"
            if (receipt.get("source_key") or [""])[0] in ("weather", "reminder"):
                profile["notice_keys"] = [*profile.get("notice_keys", [])[-15:], delivered_reply_key(receipt["archive_text"])]
            receipt.pop("archive_text", None)
            key = receipt.get("source_key") or [""]
            audit(profile, datetime.now(BEIJING), "archived", "已写入会话历史",
                  {"source": key[0], "title": receipt.get("title", "")})
            host.store.save()

    async def record_audit(self, profile, now, status, reason, generation, source=None):
        async with self.host.lock:
            if generation == self.host.generation and audit(profile, now, status, reason, source):
                self.host.store.save()

    def proactive_settings(self):
        settings = dict(self.host.config.get("proactive", {}))
        life = self.host.config.get("continuity", {})
        settings["story_candidate"] = life.get("story", False)
        settings["meal_care"] = bool(life.get("meals") and life.get("meal_care"))
        return settings

    async def save_motive(self, profile, decision, generation, inbound):
        host = self.host
        async with host.lock:
            if (host.generation != generation or host.blocking_reason()
                    or ((profile.get("emotion") or {}).get("last_inbound") or 0) != inbound):
                return False
            if profile.get("proactive_motive") != decision:
                profile["proactive_motive"] = decision
                host.store.save()
            return True

    async def proactive(self, profile, now, emotion, weather_source=None, *, reminder_only=False):
        host = self.host
        generation = host.generation
        settings = self.proactive_settings()
        if weather_source:
            settings["enabled"] = True
        lane = "reminder" if reminder_only else "weather" if weather_source is not None else "ordinary"
        occurrence = self.occurrence(profile, now, emotion) if lane == "ordinary" else None
        source, _ = selection(profile, now, settings, weather_source, reminder_only=reminder_only, occurrence=occurrence)
        if not source:
            return
        inbound = (profile.get("emotion") or {}).get("last_inbound") or 0

        async def log(status, reason):
            await self.record_audit(profile, now, status, reason, generation, source)

        async def retry(reason, minutes=30):
            async with host.lock:
                if generation != host.generation:
                    return
                finished = max(now, datetime.now(BEIJING))
                if ((profile.get("emotion") or {}).get("last_inbound") or 0) == inbound:
                    profile.setdefault("proactive_retry", {})[lane] = {
                        "reason": reason, "inbound": inbound, "retry_at": finished.timestamp() + minutes * 60,
                    }
                audit(profile, finished, "blocked", reason, source)
                host.store.save()

        async def draft_json(system, payload, *, task):
            try:
                return await host.generate_json(system, payload, task=task)
            except Exception:
                return None

        await log("candidate", "进入发送判断")
        try:
            cid, recent = await host.read_recent()
        except Exception:
            await retry("读取当前私聊失败", 15)
            return
        if not cid:
            await retry("找不到当前私聊", 15)
            return
        if weather_source:
            text = weather_source["weather_message"]
            if any(row.get("role") == "assistant" and row.get("content") == text for row in recent):
                await retry("重复天气消息")
                return False
        elif reminder_only:
            text = reminder_message(source["title"], host.config.get("weather", {}),
                                    wakeup=source.get("scheduled_qq", False))
        else:
            use_motive = settings.get("persona_motive")
            if use_motive:
                decision = await judge(host, profile, source, now, emotion, recent, inbound)
                if not await self.save_motive(profile, decision, generation, inbound):
                    await log("blocked", "人格或私聊已变化")
                    return
                await log("approved" if decision["allow"] else "deferred", REASONS[decision["reason"]])
                if not decision["allow"]:
                    return
            meal = source.get("meal")
            excerpt = source.get("excerpt") if source.get("candidate_kind") == "creative" else None
            meal_prompt = (
                f"这是{meal}的饭点关心。轻问一个问题即可，不得假设对方吃过或没吃，不催促，不建议节食。"
                if meal else ""
            )
            evidence = {"title": source["title"], "provenance": source.get("status", ""),
                        "kind": source.get("candidate_kind"), "ended_at": source.get("ended_at")}
            if excerpt:
                evidence["saved_excerpt"] = excerpt
            body = await draft_json(
                "以当前人格写一条私聊主动消息。只根据所给来源，并保留它是计划、回执、未完话题或明确提醒的区别。"
                "读最近对话，已聊过、接不上或缺乏可分享内容就返回空 text。动作可独立一行用「」括住。"
                "JSON 对象只含 text。" + style_hint(profile) + meal_prompt + (
                    "用 90 字以内写一段邀请对方看看创作草稿的引入。不要重复摘录，正文会由程序原样添加。"
                    if excerpt else ""),
                {"evidence": evidence, "recent": recent, "emotion": emotion["mood"],
                 "time": now.isoformat(), "relationship": host.config.get("relationship", {})}, task="proactive_draft",
            )
            if body is None:
                await retry("主动消息模型调用失败")
                return
            text = body.get("text")
            if not isinstance(text, str) or not text.strip() or len(text) > (100 if meal or excerpt else 350):
                await retry("模型未生成可用正文")
                return
            if excerpt:
                text = text.strip() + f"\n\n《{source['title']}》片段\n{excerpt}"
            review = await draft_json(
                "复核这条待发送的私聊。仅当有具体真实来源、与对话相符且并非重复时，返回 JSON {\"allow\":true}。"
                "时间、经历或关系边界不明确时返回 false。"
                "若来源是饭点关心，只允许友善的一句询问，不得催促、揣测用户用餐或重复已回答的问题。",
                {"text": text, "evidence": evidence, "recent": recent, "time": now.isoformat()}, task="proactive_review",
            )
            if review is None or review.get("allow") is not True:
                await retry("主动消息复核调用失败" if review is None else "未通过发送前复核")
                return
        voice = None if not reminder_only and host.config.get("delivery", {}).get("proactive_tts", True) else False
        if source.get("candidate_kind") == "creative":
            parts = host.render_creative_share(text)
        else:
            parts = await host.render_for_origin(text, host.origin, voice=voice)
        if not parts or not await host.selected_persona(host.origin, "aiocqhttp"):
            await retry("无法渲染或当前人格已变化", 15)
            return
        async with host.lock:
            if generation != host.generation:
                return
            current_cid = await host.context.conversation_manager.get_curr_conversation_id(host.origin)
            if current_cid != cid:
                if audit(profile, now, "blocked", "发送前会话已变化", source):
                    host.store.save()
                return
            checked_at = datetime.now(BEIJING)
            occurrence = self.occurrence(profile, checked_at, emotion) if occurrence else None
            if (generation != host.generation or host.blocking_reason()
                    or ((profile.get("emotion") or {}).get("last_inbound") or 0) != inbound
                    or eligible_source(profile, checked_at, settings, weather_source,
                                       reminder_only=reminder_only, occurrence=occurrence) != source):
                if audit(profile, now, "blocked", "发送前重新校验未通过", source):
                    host.store.save()
                return
            day = checked_at.date().isoformat()
            delivery_id = hashlib.sha256(f"{host.persona}/{cid}/{day}/{source['source']}/{source['id']}".encode()).hexdigest()
            receipt = {
                "id": delivery_id, "cid": cid, "day": day, "started_at": checked_at.timestamp(),
                "source_key": [source["source"], source["id"]], "status": "reserved", "title": source.get("title", ""),
            }
            profile["proactive_delivery"] = receipt
            profile["proactive_receipts"] = [
                *profile.get("proactive_receipts", [])[-399:],
                {key: receipt[key] for key in ("day", "source_key", "title", "started_at", "status")},
            ]
            audit(profile, checked_at, "reserved", "已预留发送", source)
            host.store.save()
        # A reservation survives a crash or ambiguous platform result. It prevents
        # an automatic duplicate even if the process never saw confirmation.
        try:
            delivered = await host.send_proactive(parts)
        except Exception:
            delivered = False
        async with host.lock:
            receipt["status"] = "delivered" if delivered else "unconfirmed"
            profile["proactive_receipts"][-1]["status"] = receipt["status"]
            audit(profile, datetime.now(BEIJING), receipt["status"],
                  "平台确认送达" if delivered else "送达待确认", source)
            if delivered:
                receipt["archive_text"] = text.strip()
                reminder_delivered(profile, source, checked_at)
                note_offer(profile, source, checked_at)
            host.store.save()
        if delivered:
            await self.retry_archive(profile)
        return True
