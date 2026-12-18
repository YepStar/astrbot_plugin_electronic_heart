"""Meal check-ins and explicit feedback, scoped to the bound private chat."""
from __future__ import annotations

import re


WINDOWS = (("午餐", 11, 14), ("晚餐", 17, 20))
MEAL_NAME = {"早饭": "早餐", "早餐": "早餐", "午饭": "午餐", "午餐": "午餐",
             "晚饭": "晚餐", "晚餐": "晚餐", "夜宵": "夜宵"}
STATUS = {"ate": "已经吃过", "pending": "还没吃", "skip": "这餐不吃", "offer": "提出给角色准备食物",
          "suggest": "建议角色吃某样食物"}
OPT_OUT = re.compile(r"^(?:(?:以后|今后|不用再|别再)[，, ]*)?(?:不用|别|不要|不需要|不必)(?:再)?(?:提醒|问|关心)(?:我)?(?:吃饭|吃没吃|吃了没|吃不吃|午饭|午餐|晚饭|晚餐|饭点)")
OPT_IN = re.compile(r"^(?:以后|今后)?(?:可以|麻烦|请)(?:再|继续)?(?:提醒|问|关心)(?:我)?(?:吃饭|吃没吃|吃了没|吃不吃|午饭|午餐|晚饭|晚餐|饭点)")
UNRELIABLE = re.compile(r"^(?:他说|她说|别人|假设|如果|要是|引用|想象|待会|等会)|[？?]|我(?:就)?随便说")
PENDING = re.compile(r"^(?:我(?:今天|刚才|中午|晚上)?[，, ]*)?(?:午餐|晚餐|午饭|晚饭)?(?:还没|没|来不及|暂时没)(?:来得及)?吃(?:过)?(?:早餐|午餐|晚餐|早饭|午饭|晚饭|饭)?(?:呢|啊|呀|了)?$")
SKIP = re.compile(r"^(?:我)?(?:今天|这顿|这餐|中午|晚上)?(?:就|今天)?(?:不吃|不打算吃|不想吃)(?:午餐|晚餐|午饭|晚饭|这顿|饭)?(?:了|啦|呢)?$")
EAT = re.compile(r"^(?:我(?:今天|刚才|刚刚|中午|晚上|已经|刚)*)?(?:已经|刚刚|刚)?(?:吃了|吃过|吃完|吃饱|饱了)(.*)$")
NAMED_EAT = re.compile(r"^(?:我(?:今天|刚才|刚刚|已经)*)?(?:早餐|早饭|午餐|午饭|晚餐|晚饭|夜宵)(?:已经|刚刚|刚)?(?:吃了|吃过|吃完)(.*)$")
OFFER = re.compile(r"^(?:我)?(?:给你|为你)(?:刚|已经)?(?:做了|煮了|留了|带了|准备了|买了)(.{1,28})$")
SUGGEST = re.compile(r"^(?:你(?:可以|先|要不|不如|记得)|建议你|给你推荐)(?:去)?(?:吃|尝|喝)(.{1,28})$")
FOOD_ITEM = re.compile(r"饭|粥|火锅|饺|馄饨|面|馒头|米粉|烧烤|包子|汤|菜|肉|鸡|鱼|豆|蛋|奶|果|面包|茶|咖啡|披萨|汉堡|糕|便当|外卖|三明治|零食|甜品|薯|牛排|寿司|春卷|吃的|喝的")
UNSAFE_FOOD = re.compile(r"不吃|还有|还没|待会|等会|以后|再说|不知道|可能|好像|以为|^药|^维生素|闭门羹|个亏|苦头|吗$")
MEAL_DETAILS = re.compile(r"^(?:我)?(?:刚刚|刚|已经)?(?:点|吃)(?:的是|的|了)(.{2,75})$")
NOT_A_DISH_LIST = re.compile(r"[？?：:\n]|卖完|售罄|没点|没吃|想点|想吃|没上|退了|不要|不好吃|太难吃")


def described_dishes(text):
    detail = MEAL_DETAILS.fullmatch(text.strip().rstrip("。！!"))
    if not detail or NOT_A_DISH_LIST.search(detail[1]):
        return []
    dishes = [part.strip().removeprefix("还有").strip() for part in re.split(r"[，,、]", detail[1])]
    if not 1 <= len(dishes) <= 5 or not all(re.fullmatch(r"[\u3400-\u9fffA-Za-z0-9· ]{2,20}", dish) for dish in dishes):
        return []
    return dishes if any(FOOD_ITEM.search(dish) for dish in dishes) else []


def window_at(now):
    return next((name for name, start, end in WINDOWS if start <= now.hour < end), "")


def meal_candidate(profile, now):
    meal = window_at(now)
    day = now.date().isoformat()
    if not meal or profile.get("meal_care_muted"):
        return None
    delivery = profile.get("meal_care_offer", {})
    if delivery.get("day") == day or profile.get("meal_care_ack", {}).get(meal) == day:
        return None
    if any((row.get("source_key") or [""])[0] == "meal_care" and row.get("day") == day
           for row in profile.get("proactive_receipts", [])):
        return None
    if any(row.get("day") == day and row.get("meal") == meal and row.get("subject") == "user"
           for row in profile.get("meal_feedback", [])):
        return None
    return {"source": "meal_care", "id": f"{day}:{meal}", "candidate_kind": "meal_care",
            "meal": meal, "title": f"{meal}饭点关心", "status": "北京时间处于饭点，用户未告知该餐的情况"}


def note_offer(profile, source, now):
    if source.get("source") == "meal_care":
        profile["meal_care_offer"] = {"day": now.date().isoformat(), "meal": source["meal"],
                                      "at": now.timestamp()}


def finish_food(tail):
    return tail.strip("，,。！!、 ").removeprefix("了").strip("呢呀啦啊吧").strip()[:40]


def classify_user_meal(line, in_context):
    for pattern, status in ((PENDING, "pending"), (SKIP, "skip")):
        if pattern.fullmatch(line) and (in_context or line.startswith("我") or any(name in line for name in MEAL_NAME)):
            return status, ""
    matched = NAMED_EAT.fullmatch(line) or EAT.fullmatch(line)
    if matched and (in_context or line.startswith("我") or NAMED_EAT.fullmatch(line)):
        food = finish_food(matched[1])
        if not UNSAFE_FOOD.search(food):
            return "ate", food
    return None


def observe_feedback(profile, text, now, *, keep=True):
    day = now.date().isoformat()
    active_meal = window_at(now)
    offer = profile.get("meal_care_offer", {})
    if offer.get("day") == day and 0 <= now.timestamp() - offer.get("at", 0) <= 3 * 3600:
        active_meal = offer["meal"]
    for raw in reversed(text.splitlines()):
        line = raw.strip().strip("。！!，, ")
        if not line or len(line) > 120 or UNRELIABLE.search(line):
            continue
        if OPT_OUT.match(line):
            profile["meal_care_muted"] = True
            return True
        if OPT_IN.match(line):
            profile["meal_care_muted"] = False
            return True
        meal = next((name for token, name in MEAL_NAME.items() if token in line), active_meal)
        status = classify_user_meal(line, bool(active_meal))
        subject = "user"
        if status is None:
            offer_match, suggest_match = OFFER.fullmatch(line), SUGGEST.fullmatch(line)
            if not (offer_match or suggest_match):
                continue
            food = finish_food((offer_match or suggest_match)[1])
            if not food or UNSAFE_FOOD.search(food) or (offer_match and not FOOD_ITEM.search(food)):
                continue
            subject, status = "persona", ("offer" if offer_match else "suggest", food)
        if not keep:
            if subject == "user" and meal:
                profile.setdefault("meal_care_ack", {})[meal] = day
                return True
            continue
        kind, food = status
        rows = profile.setdefault("meal_feedback", [])
        rows.append({"day": day, "at": now.timestamp(), "meal": meal, "subject": subject,
                     "status": kind, "food": food})
        profile["meal_feedback"] = rows[-80:]
        return True
    return False


def persona_food_hint(profile, now):
    day = now.date().isoformat()
    latest = next((row for row in reversed(profile.get("meal_feedback", []))
                   if row.get("subject") == "persona" and row.get("day") == day and row.get("food")), None)
    return (f"主要用户提议虚构角色可以考虑{latest['food']}，只可作为饮食计划候选。"
            if latest else "")


def feedback_hint(profile, now):
    results = []
    day = now.date().isoformat()
    if profile.get("meal_care_muted"):
        results.append("用户已明确停止饭点关心，按其偏好处理。")
    rows = [row for row in profile.get("meal_feedback", []) if row.get("day") == day
            and 0 <= now.timestamp() - row["at"] <= 6 * 3600]
    for subject in ("user", "persona"):
        latest = next((row for row in reversed(rows) if row.get("subject") == subject), None)
        if not latest:
            continue
        label = "用户刚刚自述" if subject == "user" else "用户在对话中对虚构角色"
        food = f"（{latest['food']}）" if latest.get("food") else ""
        note = "。自然承接，避免重复追问。" if subject == "user" else "。仅为提议，尚未发生。"
        results.append(f"{label}{latest.get('meal') or '用餐'}：{STATUS[latest['status']]}{food}{note}")
    return "\n".join(results)


def display_feedback(profile):
    return [{"at": row["at"], "title": " · ".join(filter(None, (
        row.get("meal"), STATUS.get(row.get("status")), row.get("food")))),
        "source": "用户自述" if row.get("subject") == "user" else "用户对角色的提议"}
        for row in profile.get("meal_feedback", [])]
