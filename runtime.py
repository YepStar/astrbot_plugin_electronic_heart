"""Daily planning and acknowledged private delivery for one persona."""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
from datetime import datetime, timedelta

from .activity import active_activity, close_day
from .agenda import snapshot_day
from .candidates import propose, recent_duplicate
from .companionship import Companionship, advance_meals
from .history import delivered_reply_key
from .continuity import keep_scene
from .emotion import BEIJING
from .life import choose_activity, validate_plan
from .life_records import conversation_receipts, diary_derivatives, diary_fingerprint
from .meals import note_offer
from .memo import reminder_delivered, reminder_message
from .operation_stats import audit, unanswered
from .proactive_motive import REASONS, judge, record as motive_record, waiting as motive_waiting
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


def selection(profile, now, settings, weather_source=None, *, reminder_only=False, rejected=None):
    if not settings.get("enabled"):
        return None, "主动私聊已关闭"
    start = settings.get("start_hour", 9)
    end = settings.get("end_hour", 22)
    if not start <= now.hour < end:
        return None, "当前不在允许触达的时段"
    inbound = float((profile.get("emotion") or {}).get("last_inbound") or 0)
    delivery = profile.get("proactive_delivery") or {}
    started = delivery.get("started_at", 0)
    if delivery.get("status") == "delivered":
        return None, "上一条已送达，等待归档"
    receipts = profile.get("proactive_receipts") or ([delivery] if delivery else [])
    day = now.date().isoformat()
    if sum(row.get("day") == day for row in receipts) >= settings.get("daily_limit", 1):
        return None, "已达到每日触达上限"
    special = reminder_only or weather_source is not None
    count, multiplier, paused = unanswered(profile, settings)
    if not special and paused:
        return None, f"连续 {count} 次未回应，等待新消息"
    if started and now.timestamp() - started < 60 * settings.get("minimum_gap", 180) * (1 if special else multiplier):
        return None, "未回应降速中" if not special and multiplier > 1 else "最短触达间隔未到"
    if not reminder_only:
        if not inbound or now.timestamp() - inbound < 60 * max(30, settings.get("idle_minutes", 90)):
            return None, "私聊空闲期未到"
        if started >= inbound and (weather_source or delivery.get("status") in {"reserved", "unconfirmed"}):
            return None, "等待用户回应或确认上一条送达"
    if not special and settings.get("persona_motive") and motive_waiting(profile, now):
        return None, "等待合适的时机"
    choices = [weather_source] if weather_source else propose(profile, now, settings)
    for source in choices:
        if (source.get("candidate_kind") == "reminder") != reminder_only:
            continue
        if any(row.get("source_key") == [source["source"], source["id"]] for row in receipts):
            reason = "此候选已有发送记录"
        elif not special and recent_duplicate(source["title"], receipts, now):
            reason = "近两天内已经触达过相似话题"
        else:
            return source, ""
        if rejected is not None:
            rejected.append((source, reason))
    return None, "暂无可用候选"


def eligible_source(profile, now, settings, weather_source=None, *, reminder_only=False):
    return selection(profile, now, settings, weather_source, reminder_only=reminder_only)[0]


class Runtime:
    def __init__(self, host):
        self.host = host
        self.task = None
        self.plan_lock = asyncio.Lock()
        self.retry_after = 0.0
        self.last_diary_attempt = float("-inf")
        self.derivative_attempts = {}
        self.companionship = Companionship(host)

    def start(self):
        self.task = asyncio.create_task(self.run())

    async def stop(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None

    async def run(self):
        while True:
            try:
                await self.tick(datetime.now(BEIJING))
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.host.log_runtime_failure(type(exc).__name__)
            await asyncio.sleep(60)

    def slots(self, profile):
        return [*self.host.plan, *profile.get("generated_plan", {}).get("slots", [])]

    async def tick(self, now):
        host = self.host
        if host.blocking_reason() or not await host.selected_persona(host.origin, "aiocqhttp"):
            return
        profile = host.store.profile(host.persona, host.origin, create=True)
        emotion = host._snapshot(profile.get("emotion"))
        await self.retry_archive(profile)
        continuity = host.config.get("continuity", {})
        chosen = choose_activity(self.slots(profile), now, emotion["activity_preference"])
        detail = profile.get("refinements", {}).get(f"{now.date()}:{chosen['id']}") if chosen else None
        async with host.lock:
            actual = active_activity(profile, now)
            changed = keep_scene(profile, chosen, actual, detail, now)
            changed = snapshot_day(profile, self.slots(profile), now.date()) or changed
            if continuity.get("conversation_receipts"):
                changed = conversation_receipts(profile, now) or changed
            if continuity.get("meals") and actual is None:
                changed = advance_meals(profile, now, chosen) or changed
            if changed:
                host.store.save()
            prior = profile.get("previous_day_mood")
            if prior and prior["date"] < now.date().isoformat():
                if close_day(profile, datetime.fromisoformat(prior["date"]).date(), prior["emotion"]):
                    host.store.save()
        settings = host.config.get("life", {})
        if settings.get("write_private_records") and time.monotonic() - self.last_diary_attempt >= 900:
            record = next((row for row in reversed(list(profile.get("day_records", {}).values()))
                           if row.get("generated_by") == "template"), None)
            if record:
                self.last_diary_attempt = time.monotonic()
                await self.write_records(record)
        if continuity.get("diary_derivatives"):
            await self.extract_diary_derivatives(profile, now)
        today = now.date().isoformat()
        if settings.get("generate_schedule") and time.monotonic() >= self.retry_after:
            if profile.get("generated_plan", {}).get("date") != today:
                self.retry_after = time.monotonic() + 900
                await self.generate_plan(profile, now, emotion)
            elif settings.get("refine_schedule"):
                self.retry_after = time.monotonic() + 300
                await self.refine_activity(profile, now, emotion)
        if any(continuity.get(name) for name in ("dreams", "yesterday", "story", "diagnostic_review", "expression_learning")):
            await self.companionship.run(profile, now, emotion, self.slots(profile))
        await host.refresh_creative_shares(profile, now)
        if await self.proactive(profile, datetime.now(BEIJING), emotion, reminder_only=True):
            return
        weather_options = host.config.get("weather", {})
        if weather_options.get("reminders"):
            snapshot = await host.weather.get(host.persona, weather_options)
            available = alerts(snapshot, datetime.now(BEIJING), weather_options)
            if available:
                key, message = available[0]
                weather_source = {"id": key, "source": "weather", "weather_message": message}
                if await self.proactive(profile, datetime.now(BEIJING), emotion, weather_source):
                    return
        if emotion["mode"] not in {"angry", "afraid", "shut"} and emotion["activity_preference"] != "quiet":
            await self.proactive(profile, datetime.now(BEIJING), emotion)
        elif host.config.get("proactive", {}).get("enabled"):
            await self.record_audit(profile, now, "blocked", "当前心境偏向安静，暂缓普通主动", host.generation)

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
            windows = free_windows(host.plan, now.date())
            slots = []
            if windows:
                world = await host.planning_context("角色当日作息 日程 生活 地点")
                if generation != host.generation:
                    return False
                try:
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
                except (ValueError, TypeError, KeyError):
                    pass
                if not slots:
                    slots = fallback_plan(today, windows, emotion["activity_preference"])
            async with host.lock:
                if (generation != host.generation or datetime.now(BEIJING).date() != now.date()
                        or (not manual and host.blocking_reason())):
                    return False
                if profile is None:
                    profile = host.store.profile(persona, origin, create=True)
                configured = {f"{today}:{slot['id']}" for slot in host.plan}
                profile["generated_plan"] = {"date": today, "slots": slots, "updated_at": time.time()}
                snapshot_day(profile, self.slots(profile), now.date())
                profile["refinements"] = {key: value for key, value in profile.get("refinements", {}).items()
                                          if key in configured}
                host.store.save()
                return True

    async def refine_activity(self, profile, now, emotion):
        if active_activity(profile, now):
            return
        slot = choose_activity(self.slots(profile), now, emotion["activity_preference"])
        if not slot:
            return
        key = f"{now.date()}:{slot['id']}"
        if key in profile.get("refinements", {}):
            return
        host = self.host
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
                    or profile.get("emotion", {}).get("last_inbound") != inbound):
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
        rejected = []
        source, blocked = selection(profile, now, settings, weather_source, reminder_only=reminder_only, rejected=rejected)
        for skipped, reason in rejected[:12]:
            await self.record_audit(profile, now, "blocked", reason, generation, skipped)
        if not source:
            if not reminder_only and (settings.get("enabled") or weather_source):
                await self.record_audit(profile, now, "blocked", blocked, generation, weather_source)
            return

        async def log(status, reason):
            await self.record_audit(profile, now, status, reason, generation, source)

        async def draft_json(system, payload, *, task):
            try:
                return await host.generate_json(system, payload, task=task)
            except Exception:
                await log("blocked", "主动消息模型调用失败")
                return {}

        await log("candidate", "进入发送判断")
        inbound = profile.get("emotion", {}).get("last_inbound")
        cid, recent = await host.read_recent()
        if not cid:
            await log("blocked", "找不到当前私聊")
            return
        if weather_source:
            text = weather_source["weather_message"]
            if any(row.get("role") == "assistant" and row.get("content") == text for row in recent):
                await log("blocked", "重复天气消息")
                return False
        elif reminder_only:
            text = reminder_message(source["title"], host.config.get("weather", {}))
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
                "JSON 对象只含 text。" + meal_prompt + (
                    "用 90 字以内写一段邀请对方看看创作草稿的引入。不要重复摘录，正文会由程序原样添加。"
                    if excerpt else ""),
                {"evidence": evidence, "recent": recent, "emotion": emotion["mood"],
                 "time": now.isoformat(), "relationship": host.config.get("relationship", {})}, task="proactive_draft",
            )
            text = body.get("text")
            if not isinstance(text, str) or not text.strip() or len(text) > (100 if meal or excerpt else 350):
                await log("blocked", "模型未生成可用正文")
                if use_motive:
                    await self.save_motive(profile, motive_record(source, now, inbound, reason="draft_rejected", minutes=30),
                                           generation, inbound)
                return
            if excerpt:
                text = text.strip() + f"\n\n《{source['title']}》片段\n{excerpt}"
            review = await draft_json(
                "复核这条待发送的私聊。仅当有具体真实来源、与对话相符且并非重复时，返回 JSON {\"allow\":true}。"
                "时间、经历或关系边界不明确时返回 false。"
                "若来源是饭点关心，只允许友善的一句询问，不得催促、揣测用户用餐或重复已回答的问题。",
                {"text": text, "evidence": evidence, "recent": recent, "time": now.isoformat()}, task="proactive_review",
            )
            if review.get("allow") is not True:
                await log("blocked", "未通过发送前复核")
                if use_motive:
                    await self.save_motive(profile, motive_record(source, now, inbound, reason="draft_rejected", minutes=30),
                                           generation, inbound)
                return
        voice = None if not reminder_only and host.config.get("delivery", {}).get("proactive_tts", True) else False
        if source.get("candidate_kind") == "creative":
            parts = host.render_creative_share(text)
        else:
            parts = await host.render_for_origin(text, host.origin, voice=voice)
        if not parts or not await host.selected_persona(host.origin, "aiocqhttp"):
            await log("blocked", "无法渲染或当前人格已变化")
            return
        day = now.date().isoformat()
        delivery_id = hashlib.sha256(f"{host.persona}/{cid}/{day}/{source['source']}/{source['id']}".encode()).hexdigest()
        async with host.lock:
            if generation != host.generation:
                return
            if (host.blocking_reason() or profile.get("emotion", {}).get("last_inbound") != inbound
                    or eligible_source(profile, datetime.now(BEIJING), settings, weather_source, reminder_only=reminder_only) != source):
                if audit(profile, now, "blocked", "发送前重新校验未通过", source):
                    host.store.save()
                return
            current_cid = await host.context.conversation_manager.get_curr_conversation_id(host.origin)
            if current_cid != cid:
                if audit(profile, now, "blocked", "发送前会话已变化", source):
                    host.store.save()
                return
            receipt = {
                "id": delivery_id, "cid": cid, "day": day, "started_at": now.timestamp(),
                "source_key": [source["source"], source["id"]], "status": "reserved", "title": source.get("title", ""),
            }
            profile["proactive_delivery"] = receipt
            profile["proactive_receipts"] = [
                *profile.get("proactive_receipts", [])[-399:],
                {key: receipt[key] for key in ("day", "source_key", "title", "started_at", "status")},
            ]
            audit(profile, now, "reserved", "已预留发送", source)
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
                reminder_delivered(profile, source, now)
                note_offer(profile, source, now)
            host.store.save()
        if delivered:
            await self.retry_archive(profile)
        return True
