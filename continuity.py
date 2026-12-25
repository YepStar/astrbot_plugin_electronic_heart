"""Private turn and life continuity, driven by observations and dated plans."""
from __future__ import annotations

import re
from datetime import datetime
from difflib import SequenceMatcher

from .agenda import current_occurrence, recent_simulations
from .agreements import agreements
from .emotion import BEIJING

FACT_FIELDS = ("location", "detail")
REPEAT_REQUEST = re.compile(r"复述|重发|重复|原话|再说一遍|再来一遍|再发(?:一遍|一次|一下)|重新发")
ACTION_LINE = re.compile(r"(?m)^[ \t]*「[^」\n]+」")
USER_PLAN = re.compile(r"(?:^|[，,。；\n])\s*(?:我)?(?:现在|接下来|一会儿|待会儿)?(?:打算|计划|准备|决定|想先)([^，,。！？!?；\n]{3,32})[。！!]?$")
TURN_CLAUSES = re.compile(r"[，,。！!；;\n]+")
STATUS_START = re.compile(r"^(?:我)?(?:现在|目前|这会儿|此刻|今天|今晚|刚刚|刚|已经|还在|还没|仍在|没法|不能|其实)")
STATUS_PREFIX = re.compile(r"^(?:我)?(?:(?:现在|目前|这会儿|此刻|今天|今晚|刚刚|已经|其实|还在|仍在|还没|正在)+)")
HISTORICAL = re.compile(r"早上|上午|昨天|之前|先前|刚才|那时|当时|上次|后来|记得你说")
CURRENT_CLAIM = re.compile(r"你(?:现在|目前|这会儿|此刻|还|正|正在|仍)?(?:在|坐着)|(?:既然|听到|听说)你")
ENDED_STATUS = re.compile(r"不再|不在|没在|已经离开|已经结束")
PRIVATE_REPLY_STYLE = (
    "直接承接用户这句话。动作可简短写在「」里，再接台词。"
    "省略回复前原本在做什么、被消息打断的铺垫。用户问起活动时，只用相关的日程或回执回答。"
    "知识库摘录是参考资料，不能写成正读的书、刚做的事或实际经历。"
)

def comparable(text):
    return "".join(re.findall(r"[\w\u4e00-\u9fff]", text.casefold()))[:400]


def similar(a, b):
    left, right = comparable(a), comparable(b)
    if not left or not right:
        return False
    if re.findall(r"\d+(?:\.\d+)?", a) != re.findall(r"\d+(?:\.\d+)?", b):
        return False
    if bool(re.search(r"不|别|没|勿|未", left)) != bool(re.search(r"不|别|没|勿|未", right)):
        return False
    if len(left) < 12 or len(right) < 12:
        return left == right
    ratio = SequenceMatcher(None, left, right, autojunk=False).ratio()
    left_pairs = {left[i:i+2] for i in range(len(left)-1)}
    right_pairs = {right[i:i+2] for i in range(len(right)-1)}
    overlap = 2 * len(left_pairs & right_pairs) / (len(left_pairs) + len(right_pairs))
    return ratio >= .72 or (min(len(left), len(right)) >= 20 and overlap >= .62)


def explicit_reply_focus(inbound):
    match = USER_PLAN.search(inbound.strip())
    return match[1].strip(" 啦呢呀啊吧") if match else ""


def user_status_clauses(inbound):
    if re.search(r"[？?「」“”]|^(?:他说|她说|别人说|如果|假如)", inbound.strip()):
        return []
    return [clause.removeprefix("我").rstrip("呢呀啊啦吧")
            for part in TURN_CLAUSES.split(inbound) if (clause := part.strip())
            and 5 <= len(clause) <= 48 and STATUS_START.match(clause)
            and not re.search(r"(?:他说|她说|你说|你在|你还|听说|好像|可能|是不是|(?:打算|计划|准备|决定))", clause)][:3]


def _status_subject(phrase):
    phrase = STATUS_PREFIX.sub("", phrase)
    if location := re.match(r"^(?:在|到达|到了)(.{2,16}?)(?:陪|找|等|看望|见|工作|上班|开会|办事|$)", phrase):
        return location[1]
    for prefix in ("赶", "坐上", "坐", "在", "到达", "到了"):
        if phrase.startswith(prefix) and len(phrase) - len(prefix) >= 2:
            return phrase.removeprefix(prefix)
    return phrase


def stale_status_reply(profile, inbound, text, now):
    """Find obsolete phases asserted again after a new first-person status."""
    current = user_status_clauses(inbound)
    if not current:
        return None
    older = [row["text"] for row in profile.get("turn_context", [])
             if row["role"] == "user" and 0 <= now - row["at"] <= 12 * 3600
             and comparable(row["text"]) != comparable(inbound)][-8:]
    old_subjects = {subject for entry in older
                    for phrase in [*user_status_clauses(entry), explicit_reply_focus(entry)]
                    if (subject := _status_subject(phrase)) and len(subject) >= 2
                    and not reply_mentions_focus(inbound, subject)}
    if not old_subjects:
        return None
    # Keep grounded replies that explicitly reflect the update. A claim that
    # puts the user back in the old situation still needs correction.
    acknowledged = any(reply_mentions_focus(text, _status_subject(phrase)) for phrase in current)
    stale = any(not HISTORICAL.search(clause) and not ENDED_STATUS.search(clause)
                and (not acknowledged or CURRENT_CLAIM.search(clause))
                and any(reply_mentions_focus(clause, subject) for subject in old_subjects)
                for clause in TURN_CLAUSES.split(text))
    return stale


def reply_mentions_focus(text, focus):
    spoken = comparable(ACTION_LINE.sub("", text))
    subject = comparable(focus)
    # The final two characters often name the subject even when the verb changes.
    return bool(subject and (subject in spoken or len(subject) >= 4 and subject[-2:] in spoken))


def replayed_speech(text, previous):
    def clauses(value):
        return [comparable(part) for part in re.split(r"[，。！？；…,.!?\n]+", ACTION_LINE.sub("", value))]

    for clause in clauses(text):
        if len(clause) < 7:
            continue
        for old in clauses(previous):
            shorter = min(len(clause), len(old))
            if shorter < 7:
                continue
            size = SequenceMatcher(None, clause, old, autojunk=False).find_longest_match().size
            if size >= 10 or size >= 7 and size / shorter >= .75:
                return True
    return False


def keep_turn(profile, role, text, now):
    clean = text.strip()[:600]
    if not clean:
        return False
    rows = profile.setdefault("turn_context", [])
    rows.append({"role": role, "text": clean, "at": now})
    profile["turn_context"] = rows[-120:]
    return True


def note_user_intent(profile, text, now):
    """Remember an explicit private agreement without treating questions as consent."""
    if any(marker in text for marker in ("？", "?", "如果", "要不要", "能不能", "曾经", "以前", "「", "“")):
        return
    match = re.match(r"^(?:我们约好(?:了)?[，,：:]?|我答应你[，,：:]?)(.{3,90})", text.strip())
    if not match:
        return
    topic = re.split(r"[。！!\n]", match.group(1), maxsplit=1)[0].strip()
    if len(topic) < 3:
        return
    rows = profile.setdefault("open_loops", [])
    if not any(similar(topic, row["topic"]) for row in agreements(profile) if row["status"] == "open"):
        rows.append({"topic": topic, "created_at": now, "status": "open"})
        profile["open_loops"] = rows[-20:]


def keep_scene(profile, plan, actual, detail, now):
    """Track transitions without treating a scheduled item as evidence."""
    slot = actual or plan
    if not slot:
        timeline = profile.get("scene_timeline", {})
        prior = timeline.pop("current", None)
        if prior:
            timeline["previous"] = prior
        return prior is not None
    day = now.astimezone(BEIJING).date().isoformat()
    key = [day, "observed" if actual else "planned", str(slot["id"])]
    current = {"key": key, "title": slot["title"], "at": now.isoformat()}
    if not actual and "start" in slot and (occurrence := current_occurrence(slot, now)):
        key[0] = occurrence["day"]
        current["ref"] = occurrence["ref"]
    if not actual and detail:
        current.update({name: str(detail.get(name) or "")[:180] for name in FACT_FIELDS})
    life = profile.setdefault("scene_timeline", {})
    prior = life.get("current")
    if prior and prior["key"] == key and prior.get("ref") == current.get("ref"):
        if any(current.get(name) != prior.get(name) for name in FACT_FIELDS):
            prior.update({key: value for key, value in current.items() if key != "at"})
            return True
        return False
    if prior:
        life["previous"] = prior
    life["current"] = current
    return True


def life_summary(profile, now=None):
    timeline = profile.get("scene_timeline", {})
    results = []
    virtual = recent_simulations(profile, now) if now else []
    refs = {item["ref"] for item in virtual}
    for item in virtual:
        end = datetime.fromtimestamp(item["ended_at"], BEIJING)
        results.append(f"角色虚拟日程已完成（{end:%m-%d %H:%M}）：{item['title']}。")
    for name, word in (("previous", "上一个时段"), ("current", "最近时段")):
        entry = timeline.get(name)
        if not entry or entry.get("ref") in refs:
            continue
        label = "活动回执" if entry["key"][1] == "observed" else "日程候选"
        place = f"，候选地点 {entry['location']}" if entry.get("location") else ""
        results.append(f"{word}（{entry['key'][0]}，{label}）：{entry['title']}{place}。")
    if results:
        results.append("换时段时自然承接；日程候选不证明活动已发生或地点已经改变。")
    if virtual:
        results.append("虚拟日程可作为角色设定中的经历。涉及用户参与、外部平台或真实地点的事实须另有证据。")
    return "\n".join(results)
