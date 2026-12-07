"""Emotion rules extracted from astrbot_plugin_fish_heart v0.5.5.

Upstream revision e886856273e82407dac148d3d197ccec0a82d938.
Copyright (c) 2026 LLL and Vivy33. See LICENSE.
The adapted methods retain the private-chat path. The host handles storage,
identity, scheduling and delivery.
"""
from __future__ import annotations

import re
import time
from typing import Any

from . import doubt as doubt_mod

DRIVES = (
    "attachment",   # 依恋：想不想他
    "curiosity",    # 好奇：想不想知道
    "reflection",   # 反刍：会不会反复想同一件事
    "duty",         # 责任：想不想做事
    "social",       # 社交：想不想说话
    "fatigue",      # 疲惫：累不累
    "intimacy",     # 亲密：身体/心上的亲近感
    "stress",       # 压力：紧张、不安
    "joy",          # 喜悦：开心程度
)

BASELINE = {
    "attachment": 45.0,
    "curiosity": 55.0,
    "reflection": 50.0,
    "duty": 50.0,
    "social": 45.0,
    "fatigue": 20.0,
    "intimacy": 40.0,
    "stress": 15.0,
    "joy": 50.0,
}

DECAY_RATE = {
    "attachment": 0.01,
    "curiosity": 0.04,
    "reflection": 0.03,
    "duty": 0.03,
    "social": 0.04,
    "fatigue": 0.05,
    "intimacy": 0.01,
    "stress": 0.05,
    "joy": 0.05,
}

HEAT_WINDOW_SEC = 10 * 60

HEAT_DIVISOR = 12.0

PRAISE_FATIGUE_WINDOW_SEC = 30 * 60

PRAISE_FATIGUE_LEVEL1 = 3   # 3–4 次：听腻了，只剩一点点正面

PRAISE_FATIGUE_LEVEL2 = 5   # 5 次及以上：夸过头了，明确不买账

PRAISE_FATIGUE_KEEP = 50    # 每人最多留 50 条时间戳，防状态膨胀

PRAISE_FATIGUE_EVENTS = ("praise_tired", "praise_bored")

FATIGUE_DAMPING = 0.5

FATIGUE_MIN_GAIN = 0.25

DAILY_GAIN_CAP = {
    "joy": 40.0,
    "social": 40.0,
    "curiosity": 30.0,
    "intimacy": 40.0,
    "attachment": 40.0,
}

DIM_CEILING = {k: 100.0 for k in
               ("joy", "social", "curiosity", "intimacy", "attachment")}

BOND_INTIMATE_AT = 66.0

BOND_CLOSE_AT = 62.0

EXP_ANXIOUS_AT = 60.0

EVENT_EFFECTS = {
    # 他说话了（普通一条）
    # 亲密 +0.1：关系靠"天天说话"慢慢变深，但只有一点点，
    # 想快还是得说甜话（夸奖/亲昵 +3.5、撒娇 +3）。依恋不吃这个。
    "user_msg": {"social": 1.8, "joy": 1.0, "curiosity": 0.5, "fatigue": 0.1,
                 "intimacy": 0.1},
    # 他分享东西（图片 / 链接 / "你看这个"）
    "share": {"curiosity": 2.5, "joy": 1.6, "social": 0.8},
    # 他求助（"帮我看看""怎么办"）——责任感被唤起，也费神
    "request": {"duty": 4.0, "social": 1.0, "fatigue": 1.0},
    # 他道歉
    "apology": {"stress": -3.0, "blame": -6.0, "joy": 2.0, "attachment": 1.0,
                "reflection": -3.0},
    # 他把话说清楚（解释原因 / 承认自己当时怎么想的）
    "explain": {"stress": -2.0, "blame": -3.0, "joy": 1.0, "reflection": -2.0},
    # 他逗她 / 调侃
    "tease": {"joy": 3.0, "intimacy": 2.0, "stress": -1.0},
    # 他说要睡了
    "goodnight": {"attachment": 2.0, "joy": 2.0, "expectation": -100.0},
    # 她主动开口后，他 30 分钟内回了
    "reply_fast": {"attachment": 4.0, "stress": -5.0, "intimacy": 2.0,
                   "expectation": -100.0, "joy": 4.0},
    # 她主动开口后，6 小时没回
    "silent_6h": {"expectation": 8.0, "attachment": -1.0, "stress": 3.0,
                  "reflection": 3.0},
    # 24 小时没回
    "silent_24h": {"stress": 10.0, "attachment": -3.0, "joy": -5.0},
    # 夸奖 / 感谢
    "praise": {"joy": 7.0, "intimacy": 3.5, "stress": -3.0, "attachment": 1.6},
    # 含蓄夸奖（"你真是我的小棉袄""你真贴心""真乖"）：
    # 算夸，但比"你真棒"轻一档——间接的夸听得出来，不该和明夸同价。
    "praise_soft": {"joy": 4.0, "intimacy": 1.8, "stress": -1.5, "attachment": 0.8},
    # 同一人反复夸：第 3–4 次"听腻了"，第 5 次起"夸过头了"。
    # 只到腻/烦：不加 blame、不扣依恋，压力也只给一点点，别让夸奖把关系聊坏。
    "praise_tired": {"joy": 1.5, "intimacy": 0.5, "stress": 0.5},
    "praise_bored": {"joy": -1.0, "stress": 2.0},
    # 责怪三档
    # 对关系的打击调小：一句重话该伤的是"情绪"（压力/喜悦/责怪），
    # 不是"关系"。当场把依恋砍掉，就只剩生气，出不来"又气又想你"。
    "blame_mild": {"stress": 6.0, "blame": 10.0, "joy": -4.0, "reflection": 2.0},
    "blame_mid": {"stress": 12.0, "blame": 25.0, "joy": -8.0, "attachment": -1.5,
                  "reflection": 3.0},
    "blame_hard": {"stress": 20.0, "blame": 40.0, "joy": -12.0, "attachment": -3.0,
                   "reflection": 5.0},
    # 真诚哄（委屈/生气等负向档或有残余责怪时）
    "comfort": {"stress": -8.0, "joy": 5.0, "attachment": 2.0, "reflection": -5.0},
    # 日常亲昵举动与想念（抱抱 / 贴贴 / 亲亲 / 摸摸头 / 揉揉头 / 蹭蹭 / 牵手 / 想你）：
    # 不再借用"夸奖"，面板直出「亲昵」，不走夸奖疲劳、也不误结算「想被夸」念头
    "affection": {"joy": 5.5, "intimacy": 3.5, "attachment": 2.2, "stress": -3.0},
    # 日常安抚 / 关心（我在呢 / 没事的 / 辛苦了 / 好啦）：
    # 没生气时表达体贴安抚，面板显示「安抚」而非「夸奖」
    "care": {"joy": 4.0, "stress": -4.0, "attachment": 1.8, "intimacy": 1.2},
    # 敷衍式哄（"行了别闹了"）
    "fake_comfort": {"blame": 10.0, "joy": -3.0, "stress": 4.0, "reflection": 2.0},
    # 委屈档里的一句不耐烦（"随便你"）：只加压、掉一点喜悦，不往责怪上再叠
    "dismissive": {"stress": 3.0, "joy": -1.0, "reflection": 1.0},
    # 求安慰 / 撒娇
    "seeking": {"attachment": 3.0, "intimacy": 3.0, "joy": 2.0},
    # 睡觉时被消息吵醒：不算责怪，只是困 + 有点烦
    "woken": {"stress": 2.0, "joy": -1.0, "fatigue": 1.0, "reflection": 1.0},
}

MODE_CALM = "calm"

MODE_WRONGED = "wronged"      # 委屈

MODE_ANGRY = "angry"          # 生气

MODE_AFRAID = "afraid"        # 害怕

MODE_SHUT = "shut"            # 回避

MODE_CN = {
    # “平静”容易被理解成“情绪没有起伏”，但它实际只是“没有在责怪你”的
    # 默认档位。用户看到“平静｜黏人”会以为状态写错了，所以这里改叫“日常”。
    MODE_CALM: "日常",
    MODE_WRONGED: "委屈",
    MODE_ANGRY: "生气",
    MODE_AFRAID: "害怕",
    MODE_SHUT: "回避",
}

RECOVERY = {
    MODE_CALM: 12.0,
    MODE_WRONGED: 30.0,
    MODE_ANGRY: 20.0,
    MODE_AFRAID: 20.0,
    MODE_SHUT: 18.0,
}

RECOVERY_ROUNDS = {
    MODE_CALM: 1, MODE_WRONGED: 1, MODE_ANGRY: 1, MODE_AFRAID: 2, MODE_SHUT: 2,
}

ANGER_JUMP_CAP = 69.0

NEGATIVE_EVENTS = ("blame_mild", "blame_mid", "blame_hard", "fake_comfort")

BLAME_FLOOR = 40.0

BLAME_FADE_PER_6H = 8.0

KW_BLAME_HARD_DIRECT = ("闭嘴", "废物", "傻逼", "讨厌你", "没用的东西", "滚开", "滚蛋",
                        "别烦我")

KW_BLAME_HARD_NEED_YOU = ("烦死了", "恶心")

KW_BLAME_MID_DIRECT = ("说了多少遍", "不听话")

KW_BLAME_MID_NEED_YOU = ("你又这样", "你又来", "怎么又", "每次都", "没用")

KW_BEN_INSULT = ("真笨", "好笨", "太笨", "笨死", "笨得", "笨猪", "笨狗",
                 "笨东西", "你笨", "笨啊", "笨呢", "是不是笨", "蠢")

KW_BLAME_EXEMPT = ("不讨厌你", "不烦你", "没烦你", "不怪你", "不是你的错",
                   "不是说你", "没说你", "不是骂你", "不是没用", "没用多久",
                   "笨蛋", "笨笨", "笨手笨脚", "笨鸟",
                   "小笨蛋", "小笨鱼", "笨鱼", "笨笨鱼", "笨蛋鱼", "小笨蛋鱼",
                   "小傻鱼", "傻鱼", "小傻子")

PET_NAMES = ("小笨蛋", "小笨鱼", "笨鱼", "笨笨鱼", "笨蛋鱼", "小笨蛋鱼",
             "小傻鱼", "傻鱼", "小傻子", "笨笨", "笨蛋", "大肥鱼")

KW_BLAME_MILD = ("你怎么", "为什么总是", "别这样", "这样不行", "这样不对",
                 "你不对", "不应该")

KW_MILD_EXEMPT = ("你怎么看", "你怎么想", "你怎么说", "你怎么打算",
                  "你怎么弄", "你怎么过", "你怎么了", "你怎么啦")

MILD_QUESTION_RE = re.compile(
    r"你怎么(?:会)?(?:知道|发现|看出|看出来|判断|确定|猜到|"
    r"想到|找到|学会|做到|弄到|打开|操作|设置)"
)

MILD_STATE_QUESTION_RE = re.compile(
    r"你怎么(?:还|还这么|这么)?"
    r"(?:醒着|醒了|醒|没睡|不睡|睡|起|来|回|在|到|走|去|"
    r"忙|有空|这么(?:晚|早|久))"
)

MILD_PRAISE_RE = re.compile(
    r"你怎么(?:会|能|可以)?(?:这么|那么|如此|真|太|好|越来越|越发)"
    r"(?:可爱|棒|厉害|优秀|了不起|乖|乖巧|贴心|懂事|温柔|善良|体贴|"
    r"贤惠|省心|听话|聪明|甜|好看|漂亮|美|帅|招人喜欢|让人喜欢|讨人喜欢|"
    r"好(?!意思|像|吧|吗|了))"
)

KW_FAKE = ("行了别闹", "别闹了", "至于吗", "多大点事", "行了行了", "随便你", "你开心就好", "小题大做")

KW_FAKE_EXEMPT = ("随便你点", "随便你选", "随便你挑", "随便你买", "随便你吃", "随便你去")

GUN_OK_TAIL = ("吧", "啊", "呀", "开", "蛋", "出去", "你")

GUN_BAD_TAIL = ("烫", "动", "轮", "筒", "雪", "珠", "轴", "落", "来", "去",
                "回", "过", "进", "下", "上", "边")

GUN_LEAD_OK = "，,。！？!?、 \n你给我"

def _hits_fake(text: str) -> bool:
    """命中"敷衍"——但"随便你点什么都行"是把选择权给他，不算。"""
    for k in KW_FAKE:
        if k not in text:
            continue
        if k == "随便你" and any(x in text for x in KW_FAKE_EXEMPT):
            continue
        return True
    return False

def _blame_probe(text: str) -> str:
    """把"其实不是在骂她"的说法先抹掉，再拿去做责怪匹配。"""
    probe = text or ""
    for k in KW_BLAME_EXEMPT:
        if k in probe:
            probe = probe.replace(k, "□" * len(k))
    return probe

DEFENSE_CLAUSE_RE = re.compile(
    r"(?:谁|他)(?:敢)?(?:骂|说|欺负|惹|凶)你[^，。！？!?；;\n]*"
)

REPORT_CLAUSE_RE = re.compile(
    r"([^，,。！？!?；;\n]{1,10})"
    r"(?:说|說|骂|罵|讲|講|嫌|觉得|覺得|吐槽|抱怨)你"
    r"[^，,。！？!?；;\n]*"
)

_REPORT_FIRST_PERSON_RE = re.compile(
    r"(?:^|[^跟对對向同和朝给給替帮幫让讓叫])"
    r"我(?:自己|个人|個人|本人|们|們)?"
    r"(?:也|都|就|才|又|还|還|还是|還是|真|真的|真心|很|好|太|挺|非常|特别|特別|"
    r"有点|有點|有些|一直|总是|總是|总|總|老|老是|倒|反而|其实|其實|实在|實在|"
    r"确实|確實|的确|的確|只是|只|就是|本来|本來|原本|简直|簡直|完全|彻底|徹底|"
    r"现在|現在|刚才|剛才|刚刚|剛剛|突然|忽然|好像|似乎|仿佛|大概|可能|是|"
    r"越来越|越來越|越发|越發)*$"
)

_REPORT_NEG_RE = re.compile(
    r"(?:不(?:太|算|会|會|敢|想|是|是在|怎么|怎麼)?|"
    r"没|沒|没有|沒有|并非|並非|未|别|別|莫|勿|从未|從未|从没|從沒|没在|沒在)$"
)

CLAUSE_IMPERATIVE_RE = re.compile(
    r"^(?:你给我|给我)?"
    r"(?:闭嘴|滚(?:开|蛋|出去)?|别烦我|别这样|少废话)"
    r"(?:吧|啊|呀|了|啦)?$"
)

_CLAUSE_SPLIT_RE = re.compile(r"([，,。！？!?；;\n])")

_FORWARD_BLOCK_HEADER_RE = re.compile(
    r"^\s*\[(?:聊天记录|合并转发|转发(?:的)?聊天记录|转发消息|转发)\]\s*(?:$|[:：]|\s+)"
)

_FORWARD_SPEAKER_LINE_RE = re.compile(r"^\s*QQ用户(?:\s*\(\d+\))?\s*[:：]")

_INLINE_REPLY_TAG_RE = re.compile(r"^\s*\[(?:回复|引用)[^\]]{1,120}\]\s*")

def _extract_event_message_chain(event: Any) -> list[Any] | None:
    """尽最大可能取出消息事件里的原始组件列表；取不到返回 None。"""
    if event is None:
        return None
    try:
        getter = getattr(event, "get_messages", None)
        if callable(getter):
            raw = getter()
            if not isinstance(raw, (list, tuple)) and hasattr(raw, "chain"):
                raw = getattr(raw, "chain", None)
            if isinstance(raw, (list, tuple)):
                return list(raw)
    except Exception:
        pass
    try:
        obj = getattr(event, "message_obj", None)
        raw = getattr(obj, "message", None) if obj is not None else None
        if not isinstance(raw, (list, tuple)) and hasattr(raw, "chain"):
            raw = getattr(raw, "chain", None)
        if isinstance(raw, (list, tuple)):
            return list(raw)
    except Exception:
        pass
    return None

def _strip_forwarded_text(text: str, event: Any = None) -> tuple[str, bool]:
    """剥离合并转发聊天记录与内联引用前缀，返回 (用户本人发言, 是否含转发块)。

    双层识别：
    1) 消息链组件层：存在 Nodes / Node / Forward 组件时，仅保留 Plain 组件里的用户原话；
    2) 文本标记层：剥离 [聊天记录] / [合并转发] / [转发] 起的转发正文与 QQ用户: 行，
       并剥去开头 [回复 ...] / [引用 ...] 括注（只删括注本身，保留后面的本人发言）。
    """
    had_forward = False
    source = str(text or "")

    msgs = _extract_event_message_chain(event)
    if msgs is not None:
        has_forward_comp = any(
            type(seg).__name__.lower() in ("nodes", "node", "forward")
            for seg in msgs
        )
        if has_forward_comp:
            had_forward = True
            plain_parts: list[str] = []
            for seg in msgs:
                if type(seg).__name__.lower() == "plain":
                    pt = str(getattr(seg, "text", "") or "").strip()
                    if pt:
                        plain_parts.append(pt)
            source = "\n".join(plain_parts)

    # 先剥去句首可能出现的 [回复 ...] / [引用 ...] 括注（最多剥 3 层，不吃后面的本人原话）
    for _ in range(3):
        m = _INLINE_REPLY_TAG_RE.match(source)
        if not m:
            break
        source = source[m.end():]

    if not source.strip():
        return "", had_forward

    kept_lines: list[str] = []
    for line in source.splitlines():
        if _FORWARD_BLOCK_HEADER_RE.match(line):
            had_forward = True
            break
        if _FORWARD_SPEAKER_LINE_RE.match(line):
            had_forward = True
            continue
        kept_lines.append(line)

    return "\n".join(kept_lines).strip(), had_forward

def _strip_third_party(text: str) -> str:
    """抹掉没有第二人称、也不是对她祈使的小句。

    这样不需要枚举“我室友/我同事/我朋友”等主语：
    “他就是个傻逼，你不用管他”里，前一句没有“你”、不是祈使句，
    直接跳过；后一句有“你”但没有脏词，不会凑成责怪。
    """
    parts = _CLAUSE_SPLIT_RE.split(text or "")
    out: list[str] = []
    for part in parts:
        if not part:
            continue
        if _CLAUSE_SPLIT_RE.fullmatch(part):
            out.append(part)
            continue
        if "你" in part or CLAUSE_IMPERATIVE_RE.match(part.strip()):
            out.append(part)
        else:
            out.append("□" * len(part))
    return "".join(out)

def _strip_defense(text: str) -> str:
    probe = DEFENSE_CLAUSE_RE.sub("", text or "")

    def _drop_report(m: re.Match) -> str:
        sub = m.group(1) or ""
        if _REPORT_NEG_RE.search(sub):
            return ""
        if _REPORT_FIRST_PERSON_RE.search(sub):
            return m.group(0)
        return ""

    return REPORT_CLAUSE_RE.sub(_drop_report, probe)

def _hits_gun(text: str) -> bool:
    """"滚"单独使用才算重责；粘在别的词里（滚烫/滚动/滚去睡）不算。"""
    t = text or ""
    if "给我滚" in t or "滚出去" in t:
        return True
    start = 0
    while True:
        i = t.find("滚", start)
        if i < 0:
            return False
        start = i + 1
        # 前面黏着别的字 → 滚烫 / 水滚了
        if i > 0 and t[i - 1] not in GUN_LEAD_OK:
            continue
        tail = t[i + 1:]
        # 后面黏着"动/去/烫"这类 → 滚动 / 滚去睡
        if tail and any(tail.startswith(b) for b in GUN_BAD_TAIL):
            continue
        if not tail or t[i + 1] in "，,。！？!?、 \n":
            return True
        if any(tail.startswith(g) for g in GUN_OK_TAIL):
            return True

def _hits_blame_hard(text: str) -> bool:
    probe = _blame_probe(text)
    if any(k in probe for k in KW_BLAME_HARD_DIRECT):
        return True
    # "烦死了""恶心"在说工作、说电影时也常用，必须句中出现"你"才算冲她
    if "你" in probe and any(k in probe for k in KW_BLAME_HARD_NEED_YOU):
        return True
    return _hits_gun(probe)

def _hits_blame_mid(text: str) -> bool:
    probe = _blame_probe(text)
    if any(k in probe for k in KW_BLAME_MID_DIRECT):
        return True
    # "你又熬夜了""这个没用"都不是在骂她；要求这一句里有"你"
    if "你" not in probe:
        return False
    if any(k in probe for k in KW_BLAME_MID_NEED_YOU):
        return True
    # 昵称句里的"笨"按打趣算："小笨鱼你真笨"不记，"小笨鱼你没用"照记
    if any(k in (text or "") for k in PET_NAMES):
        return False
    # "笨"只认明确骂法："你真笨""笨死了"算，"小笨鱼你在干嘛"不算
    return any(k in probe for k in KW_BEN_INSULT)

BUYING_OUT_PREFIX = "你"

BUYING_BAD_NEXT = "是"

def _hits_buying(text: str) -> bool:
    """"不应该"只在「你 + 不应该 + 动词」这种明确指向时才算责怪。

    「不应该是你选真心话还是大冒险吗」是反问式确认，问的是规则不是她；
    「不应该骗我」省了主语、对象不明，也不记。
    """
    t = text or ""
    start = 0
    while True:
        i = t.find("不应该", start)
        if i < 0:
            return False
        start = i + 1
        if i == 0 or t[i - 1] != BUYING_OUT_PREFIX:
            continue
        if t[i + 3:i + 4] == BUYING_BAD_NEXT:
            continue
        return True

def _hits_blame_mild(text: str) -> bool:
    """轻责——"你怎么看""你怎么想"是提问，不是责怪。"""
    # 带昵称的"你怎么这么笨/这么可爱"是打趣，不是责怪；
    # 真骂人会带硬词，仍会被 hard/mid 抓住。
    if any(k in (text or "") for k in PET_NAMES):
        return False
    for k in KW_BLAME_MILD:
        if k not in text:
            continue
        if k == "你怎么" and (
            any(x in text for x in KW_MILD_EXEMPT)
            or MILD_QUESTION_RE.search(text)
            or MILD_STATE_QUESTION_RE.search(text)
            or MILD_PRAISE_RE.search(text)
        ):
            continue
        if k == "不应该" and not _hits_buying(text):
            continue
        return True
    return False

KW_AFFECTION = (
    "抱抱", "亲亲", "贴贴", "抱着你", "搂着你",
    "摸摸头", "摸头", "揉揉头", "拍拍头", "顺毛", "蹭蹭", "牵手", "拉拉手", "牵牵手",
    "想你",
)

_AFFECTION_EXTRA_RE = re.compile(
    r"(?:摸摸|揉揉|拍拍)你(?:的)?头|(?:牵着|拉着|牵牵|拉拉)你(?:的)?手"
)

KW_COMFORT_CARE = (
    "对不起", "抱歉", "我错了", "别生气", "不气了", "哄",
    "我在呢", "乖", "没事的", "原谅", "辛苦了", "好啦",
)

KW_COMFORT = KW_COMFORT_CARE + KW_AFFECTION

_COMFORT_NEG_RE = re.compile(
    r"(?:不想要|不想|不要|不给|不让|不准|不许|不跟你|不和你|不|别|没)"
    r"(?:再)?(?:跟你|和你|给我|让我|来|去)?"
    r"(?:贴贴|抱抱我|抱抱|抱你|抱我|亲亲|抱着你|搂着你|搂你|"
    r"摸摸你(?:的)?头|揉揉你(?:的)?头|拍拍你(?:的)?头|"
    r"摸摸头|摸头|揉揉头|拍拍头|顺毛|蹭蹭|"
    r"牵手|拉拉手|牵牵手|(?:牵着|拉着|牵牵|拉拉)你(?:的)?手)"
)

_MISS_NEG_RE = re.compile(r"(?<!不是)(?:不想你|没想你|别想你)")

_CENGCENG_BAD_RE = re.compile(r"蹭蹭(?:热|网|饭|课|车|空|灰|泥|油|鞋|地|墙)")

KW_PRAISE = ("厉害", "真棒", "太棒", "好棒", "优秀", "了不起", "佩服",
             "可爱", "喜欢你", "爱你", "谢谢")

PRAISE_STRONG_RE = re.compile(
    r"你(真|太|好)棒"
    r"|你(真|太|好)厉害"
    r"|你真(优秀|可爱|了不起)"
    r"|你真好|你对我真好|真好(呀|啊|呢)"
    r"|(真|太|好)牛(逼|啊|了|！|!|$)"
    r"|夸(夸)?你|值得夸|该夸夸"
)

PRAISE_NEG_RE = re.compile(
    r"不(够|太)?(厉害|棒|优秀|可爱|乖巧|贴心|懂事|温柔|乖|省心|听话|善良)"
)

KW_PRAISE_SOFT = (
    "小棉袄", "贴心", "懂事", "温柔", "贤惠", "善良", "体贴", "乖巧",
    "省心", "乖宝宝", "乖孩子", "真乖", "好乖", "最乖", "很乖", "挺乖",
    "这么乖", "真听话", "好听话", "小天使",
)

PRAISE_BARE_GUAI_RE = re.compile(r"^乖(呀|哦|啦|哈|～|~|!|！|。|，|,)*$")

PRAISE_SOFT_THIRD = ("我妈", "我爸", "我女儿", "我儿子", "我朋友", "我室友",
                     "我舍友", "我同事", "我妹", "我姐", "我哥", "我弟",
                     "他们", "她们", "别人", "他", "她")

PRAISE_SOFT_OBJECT = (
    "这件", "那条", "这首", "这本", "这部", "这个", "那个", "这些", "那些",
    "孩子", "小孩", "小朋友", "狗", "猫", "歌", "电影", "书", "衣服", "裙子",
    "好看", "好听", "好吃", "好玩", "好喝",
)

PRAISE_SOFT_QUESTION_RE = re.compile(r"是不是|有没有|难道")

PRAISE_SOFT_COMFORT = ("别闹", "别哭", "别气", "别怕", "别急", "别吵", "不哭")

def _hits_praise(text: str, soft: bool = True) -> str:
    """夸奖识别，返回 "praise"（明确）/ "praise_soft"（含蓄）/ ""（不算）。

    `soft=False` 时退回旧口径：只认明确夸奖词。
    """
    t = (text or "").strip()
    if not t or PRAISE_NEG_RE.search(t):
        return ""
    if any(k in t for k in KW_PRAISE) or PRAISE_STRONG_RE.search(t):
        return "praise"
    if soft and _hits_praise_soft(t):
        return "praise_soft"
    return ""

def _hits_praise_soft(text: str) -> bool:
    """间接夸奖：必须能确认是在夸她，而不是在说别人、哄小孩或反问。"""
    t = (text or "").strip()
    if not t or any(k in t for k in PRAISE_SOFT_COMFORT):
        return False
    # 问句不算："你贴心吗""你乖不乖"
    if t.rstrip("。！!～~ ").endswith(("吗", "么", "不")):
        return False
    if PRAISE_SOFT_QUESTION_RE.search(t):
        return False
    hit = any(k in t for k in KW_PRAISE_SOFT) or bool(PRAISE_BARE_GUAI_RE.match(t))
    if not hit:
        return False
    # 没有"你"、却在说别人 → 不算
    if "你" not in t and any(k in t for k in PRAISE_SOFT_THIRD):
        return False
    # 没有"你"的时候只接受很短的、明显在说她的说法（"小棉袄""真乖"）；
    # 出现"这件/歌/孩子/狗/好看"这类主体词，就当成在说别的东西。
    if "你" not in t and (
        len(t) > 6 or any(k in t for k in PRAISE_SOFT_OBJECT)
    ):
        return False
    return True

def _comfort_not_for_her(text: str) -> bool:
    """日常档里"乖/抱抱/想你/贴贴/摸摸头/蹭蹭"归入亲昵或安抚；但"狗挺乖的""猫过来贴贴""给猫顺毛"
    说的是别人/别的东西，不能算对她。"""
    t = (text or "").strip()
    if "你" in t:
        return False
    return any(k in t for k in PRAISE_SOFT_THIRD + PRAISE_SOFT_OBJECT)

def _clean_comfort_text(text: str) -> str:
    """剥掉否定亲近表达、否定想念与非亲昵语境的“蹭蹭”，再用于亲昵/哄她与念头判定。"""
    cleaned = _COMFORT_NEG_RE.sub("", text or "")
    cleaned = _MISS_NEG_RE.sub("", cleaned)
    return _CENGCENG_BAD_RE.sub("", cleaned)

def _has_affection_kw(cleaned: str) -> bool:
    return any(k in cleaned for k in KW_AFFECTION) or bool(
        _AFFECTION_EXTRA_RE.search(cleaned)
    )

def _has_comfort_kw(cleaned: str) -> bool:
    return any(k in cleaned for k in KW_COMFORT) or bool(
        _AFFECTION_EXTRA_RE.search(cleaned)
    )

def _hits_affection(text: str) -> bool:
    """判断是否包含面向她的亲昵举动或想念（抱抱/贴贴/亲亲/摸摸头/蹭蹭/牵手/想你等）。"""
    t = (text or "").strip()
    if not t or PRAISE_NEG_RE.search(t) or _comfort_not_for_her(t):
        return False
    cleaned = _clean_comfort_text(t)
    if not _has_affection_kw(cleaned):
        return False
    # 纯“抱抱我”是讨抱撒娇，留给 seeking
    ask_hug = ("抱抱我" in cleaned) and not (
        any(k in cleaned for k in KW_AFFECTION if k != "抱抱")
        or bool(_AFFECTION_EXTRA_RE.search(cleaned))
    )
    return not ask_hug

def _hits_comfort(text: str) -> bool:
    """判断是否构成真诚哄/安抚/亲昵（剥离否定亲近词与非亲昵蹭蹭，保留「抱抱我」讨抱让路，排除夸奖否定与第三方）。"""
    t = (text or "").strip()
    if not t or PRAISE_NEG_RE.search(t) or _comfort_not_for_her(t):
        return False
    cleaned = _clean_comfort_text(t)
    if not _has_comfort_kw(cleaned):
        return False
    # "抱抱我"是他在讨抱（撒娇），不是他在哄她；只有"抱抱我"且没有别的哄/亲昵词时让给 seeking
    ask_hug = ("抱抱我" in cleaned) and not (
        any(k in cleaned for k in KW_COMFORT if k != "抱抱")
        or bool(_AFFECTION_EXTRA_RE.search(cleaned))
    )
    return not ask_hug

KW_SEEK_SELF = ("难受", "不开心", "委屈", "想哭", "哭了", "撑不住",
                "害怕", "好怕", "有点怕")

_SEEK_PHRASE_RE = re.compile(
    r"(?<!不)(?<!别)(?<!没)(?<!不想)(?<!不要)(?<!不想要)(?<!没想)(?:抱抱我|要抱)"
)

def _hits_seek(text: str) -> bool:
    """求安慰 / 撒娇：只认"在说自己的情绪"，问她的情绪不算。

    "你是不是委屈了""你委屈吗"是在关心她——不该白送依恋/亲密，
    更不该把"想他"的念头当成被满足（那句"想知道他有没有想我"会被直接完成）。
    """
    t = text or ""
    if _SEEK_PHRASE_RE.search(_COMFORT_NEG_RE.sub("", t)):
        return True
    has_me = "我" in t
    has_you = "你" in t
    for k in KW_SEEK_SELF:
        i = t.find(k)
        while i >= 0:
            before = t[max(0, i - 3):i]
            if "我" in before:
                return True
            if "你" in before or (has_you and not has_me):
                # 紧挨着"你"，或者整句在问她（有"你"没"我"）：不算撒娇
                i = t.find(k, i + 1)
                continue
            if not has_you:
                # 没提她，就是他在说自己的事（"今天好难受"）
                return True
            i = t.find(k, i + 1)
    return False

KW_APOLOGY = (
    "对不起", "抱歉", "我错了", "是我不对", "不该凶", "原谅我",
    "是我不好", "我道歉", "向你道歉", "对不住",
)

KW_EXPLAIN = (
    "听我解释", "我解释一下", "我解释", "我说清楚", "我跟你说清楚",
    "我不是那个意思", "我没那个意思", "我没有那个意思", "我不是故意",
    "不是故意", "我不是有意的", "我之所以", "是因为我", "因为当时",
    "我承认", "我刚才在", "我刚才因为", "我刚才不是", "我刚才在忙",
    "我刚才没看到", "我刚才没注意", "我刚才手机", "我刚才开会",
    "我刚才加班", "我刚才睡着了", "我刚刚在", "我刚刚因为", "我刚刚不是",
    "我刚刚没", "我刚刚手机", "我当时在", "我当时", "当时我",
    "你先听我说", "你听我说", "听我说", "手机没电", "手机静音",
    "没看到消息", "我没看到", "我没注意", "没注意看", "没来得及回",
    "消息被刷", "在忙没看到",
)

def _hits_explain(text: str) -> bool:
    return any(k in (text or "") for k in KW_EXPLAIN)

KW_GOODNIGHT = ("晚安", "我睡了", "去睡了", "睡觉了", "先睡", "睡啦", "去睡")

_GOODNIGHT_NEG_RE = re.compile(
    r"(?:千万别|先别|可别|别|不要|不想|不准|不许|不能|不|还没|没)"
    r"(?:给我|跟我|对我|和你|跟你|再|快|早点|急着|这么早)?"
    r"(?:说|道)?"
    r"(?:晚安|去睡|先睡|睡觉|睡啦|睡了|睡)"
)

_GOODNIGHT_CLAUSE_RE = re.compile(r"[^，,。！!？?；;\n]+[？?]?")

_GOODNIGHT_META_RE = re.compile(
    r"(?:睡前(?:自然)?(?:道|发|主动)?晚安|晚安(?:功能|模式|提示|机制|开关|抓包|拆台|测试|模板|文案|脚本|配置|触发|消息|词)"
    r"|(?:道|说)(?:过|完)晚安|(?:发|回|说)了(?:个|一声|一句)?晚安"
    r"|(?:功能|机制|触发|测试|配置|开关|抓包|拆台|代码|逻辑|规则))"
)

_GOODNIGHT_Q_WORDS_RE = re.compile(
    r"(?:是不是|有没有|要不要|能不|行不|怎么|为什么|为啥|几点|什么时候|干嘛|难道)"
)

_GOODNIGHT_TAIL_Q_RE = re.compile(
    r"(?:晚安|我睡了|去睡了|睡觉了|先睡|睡啦|去睡)(?:了)?(?:吗|么|没(?:有)?|不|嘛)?[？?]"
    r"|(?:晚安|我睡了|去睡了|睡觉了|先睡|睡啦|去睡)(?:了)?(?:吗|么|没(?:有)?)(?=$|[？?！!~～\s])"
)

_GOODNIGHT_URGE_HER_RE = re.compile(
    r"(?:(?<![陪跟和给帮替想爱抱亲哄])(?:你|您)[^，,。！!？?；;\n]{0,4}"
    r"|(?:快点|快|赶紧|早点|赶快|抓紧|乖乖|好好)(?:去)?"
    r"|(?:叫|让|劝|催|陪|哄|带)(?:你|您))"
    r"(?:去睡了|睡觉了|先睡|睡啦|去睡)"
)

_GOODNIGHT_SELF_SLEEP_RE = re.compile(
    r"(?<![给帮替叫让劝催陪哄带])我(?:也|先|就|要|得|准备|打算|快|早点|赶紧|先去|也去|要去|准备去|打算去|快去|早点去|补(?:个)?觉|困了|累了){0,3}"
    r"(?:睡了|去睡了|睡觉了|先睡|睡啦|去睡)"
)

_GOODNIGHT_THIRD_RE = re.compile(
    r"(?:室友|舍友|同学|同事|朋友|家人|我爸|我妈|老爸|老妈|我哥|我姐|我弟|我妹|"
    r"儿子|女儿|孩子|小孩|猫|狗|宠物|别人|群友|老板|领导|他们|她们|他|她|它)"
)

_GOODNIGHT_THIRD_GN_RE = re.compile(
    r"(?:(?:给|跟|对|向)(?:室友|舍友|同学|同事|朋友|家人|我爸|我妈|老板|领导|别人|群友|他们|她们|他|她)[^，,。！!？?；;\n]{0,4}晚安"
    r"|(?:室友|舍友|同学|同事|朋友|家人|我爸|我妈|老板|领导|别人|群友|他们|她们|他|她)[^，,。！!？?；;\n]{0,4}(?:说|发|道|回)[^，,。！!？?；;\n]{0,2}晚安)"
)

_GOODNIGHT_PAST_OR_IF_RE = re.compile(
    r"(?:昨天|昨晚(?!安)|昨夜|前天|之前|以前|上次|那次|那晚(?!安)|如果|要是|假如|万一|假设)"
)

_KW_GOODNIGHT_SLEEP_ONLY = tuple(k for k in KW_GOODNIGHT if k != "晚安")

def _goodnight_kind(text: str) -> str:
    """判定用户是否向她道晚安或说自己要去睡：返回 'goodnight' / 'sleep' / ''。

    - 统一先剔除否定与劝留表达，排除问句、第二人称劝睡、第三方主语、功能讨论与过去/假设语境；
    - 返回值区分明确含「晚安」（'goodnight'）与仅说「去睡了/先睡了/睡啦」（'sleep'），
      供晚安抓包起因与拆台 prompt 按场景自然区分。
    """
    t = (text or "").strip()
    if not t:
        return ""
    found = ""
    for raw_seg in _GOODNIGHT_CLAUSE_RE.findall(t):
        raw_seg = raw_seg.strip()
        if not raw_seg:
            continue
        has_qmark = raw_seg.endswith(("?", "？"))
        seg = _GOODNIGHT_NEG_RE.sub("", raw_seg).strip()
        if not seg or not any(k in seg for k in KW_GOODNIGHT):
            continue
        if _GOODNIGHT_META_RE.search(raw_seg):
            continue
        if has_qmark or _GOODNIGHT_Q_WORDS_RE.search(seg) or _GOODNIGHT_TAIL_Q_RE.search(seg):
            continue
        if "晚安" in seg:
            if _GOODNIGHT_THIRD_GN_RE.search(seg) or _GOODNIGHT_PAST_OR_IF_RE.search(seg):
                continue
            return "goodnight"
        if any(k in seg for k in _KW_GOODNIGHT_SLEEP_ONLY):
            if _GOODNIGHT_PAST_OR_IF_RE.search(seg):
                continue
            if not _GOODNIGHT_SELF_SLEEP_RE.search(seg):
                if _GOODNIGHT_THIRD_RE.search(seg):
                    continue
                if _GOODNIGHT_URGE_HER_RE.search(seg):
                    continue
            if not found:
                found = "sleep"
    return found

def _hits_goodnight(text: str) -> bool:
    return bool(_goodnight_kind(text))

KW_REQUEST = ("帮我", "帮忙", "怎么办", "怎么做", "教教我", "帮我看看", "看下这个")

KW_SHARE = ("你看这个", "给你看", "分享", "http", "www.", "你看过", "快看")

KW_TEASE = ("逗你", "开玩笑", "吃醋", "小傻瓜", "笨蛋", "是不是喜欢我")

def clamp(v: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, v))

def mode_of(blame: float) -> str:
    """责怪压力 → 状态档位（平静 / 委屈 / 生气 / 害怕 / 回避）。"""
    if blame >= 80.0:
        return MODE_SHUT
    if blame >= 70.0:
        return MODE_AFRAID
    if blame >= 55.0:
        return MODE_ANGRY
    if blame >= 25.0:
        return MODE_WRONGED
    return MODE_CALM

def mood_label(
    drives: dict,
    expectation: float = 0.0,
    doubt: float = 0.0,
    doubt_kind: str = "",
    mode: str = MODE_CALM,
    doubt_code: str = "",
) -> str:
    """由九维、期待值与怀疑值推导一个"心情"标签——给面板展示和心境注入共用。

    档位（平静/委屈/生气/害怕/回避）只看责怪压力，是行为档；
    心情则是九维、等待期待与怀疑当下的样子，用来回答"她现在什么状态"。
    """
    g = lambda k: float(drives.get(k, 0.0))  # noqa: E731
    if g("stress") >= 50:
        return "紧绷"
    if g("fatigue") >= 65:
        return "累了"
    # 等太久、期待高涨时优先显出「着急」，避免高依恋角色永远只显示「黏人」
    if float(expectation or 0.0) >= EXP_ANXIOUS_AT:
        return "着急"
    if (
        doubt_mod is not None
        and not doubt_mod.is_doubt_suppressed(mode)
        and doubt_mod.doubt_level(doubt) > 0
    ):
        return doubt_mod.mood_cn_for_kind(
            str(doubt_kind or doubt_mod.KIND_CATCH),
            doubt_mod.doubt_level(doubt),
            code=doubt_code,
        )
    # 黏人比"开心"更具体：依恋和亲密都很高时，她此刻是黏着你的状态。
    # 66 而不是 80：关系型维度只靠夸奖/撒娇/及时回推动，正常用量到 60-70，
    # 用 80 当门槛的话这两个心情永远不会出现。
    if g("attachment") >= BOND_INTIMATE_AT and g("intimacy") >= BOND_INTIMATE_AT:
        return "黏人"
    # 依恋高但还没那么亲密：想靠近，但还端着
    if g("attachment") >= BOND_CLOSE_AT:
        return "想亲近"
    # 74 而不是 85：每日收益上限把喜悦的天花板定在 ~75，
    # 用 85 的话「开心」这个心情永远不会出现。
    if g("joy") >= 74:
        return "开心"
    if g("reflection") >= 65:
        return "走神"
    if g("curiosity") >= 66:
        return "好奇"
    return "平常"


class PrivateEmotionRules:
    def _heat_factor(self, name: str) -> float:
        """同类事件在 HEAT_WINDOW 内第 n 次发生时的增益系数（1 → 0）。

        只对"正向"增量生效（见 `_apply_event`）：聊 30 条 ≈ 11 件的份量，
        但隔一会儿再说话又回到满份——所以是"别一晚上聊满"，不是"永远涨不动"。
        """
        now = time.time()
        book = self.state.get("event_heat")
        if not isinstance(book, dict):
            book = {}
            self.state["event_heat"] = book
        rows = [t for t in (book.get(name) or []) if now - float(t) <= HEAT_WINDOW_SEC]
        factor = 1.0 / (1.0 + len(rows) / HEAT_DIVISOR)
        rows.append(now)
        # 只留窗口内可能出现的条数：1 分钟 3 条也才 30 条，200 已经够宽
        book[name] = rows[-200:]
        return factor

    def _clip_daily_gain(self, k: str, delta: float) -> float:
        """截断到本周期（开启作息按起床时间切天，关闭按自然日）的剩余额度；返回真正允许加的量。

        它只管"往上涨"，不管回落、也不管负向事件——
        所以她该难过还是会难过，只是没法一天之内被夸到天上。
        """
        cap = self._daily_gain_cap(k)
        if not cap:
            return delta
        st = self.state
        day = self._logical_day()
        if st.get("daily_gain_day") != day:
            st["daily_gain_day"] = day
            st["daily_gain"] = {}
        book = st.get("daily_gain")
        if not isinstance(book, dict):
            book = {}
            st["daily_gain"] = book
        used = float(book.get(k, 0.0) or 0.0)
        room = cap - used
        if room <= 0:
            return 0.0
        take = min(delta, room)
        book[k] = used + take
        return take

    def _apply_event(self, name: str, weight: float = 1.0) -> dict[str, float]:
        eff = EVENT_EFFECTS.get(name)
        if not eff:
            return {}
        st = self.state
        drives = st["drives"]

        heat = 1.0 if name in PRAISE_FATIGUE_EVENTS else self._heat_factor(name)
        applied: dict[str, float] = {}
        for k, dv in eff.items():
            delta = float(dv) * weight
            if not delta:
                continue
            if k == "blame":
                old_b = float(st.get("blame_pressure", 0.0))
                new_b = clamp(old_b + delta)
                # 重责也不能从委屈/平静一步跳过生气：先停在生气上沿，
                # 下一次责怪再进害怕/回避。已经生气的人不封顶。
                if (
                    name in NEGATIVE_EVENTS
                    and mode_of(old_b) in (MODE_CALM, MODE_WRONGED)
                    and new_b >= 70.0
                ):
                    new_b = ANGER_JUMP_CAP
                st["blame_pressure"] = new_b
                applied[k] = applied.get(k, 0.0) + (new_b - old_b)
            elif k == "expectation":
                old_e = float(st.get("expectation", 0.0))
                st["expectation"] = clamp(old_e + delta)
                applied[k] = applied.get(k, 0.0) + (st["expectation"] - old_e)
            elif k in drives:
                old = float(drives.get(k, BASELINE[k]))
                if delta > 0 and k == "fatigue":
                    # 越累越难更累：留个 25% 的下限，长聊仍然比短聊累
                    delta *= max(
                        FATIGUE_MIN_GAIN, 1.0 - FATIGUE_DAMPING * old / 100.0
                    )
                    if delta <= 0:
                        continue
                # 越接近 100 增益越小：不然一聊就贴顶、之后再也不动。
                # 疲惫和压力不做这个抑制——它们是"代价"，累了就是累了，攒着才算数。
                elif delta > 0 and k not in ("fatigue", "stress"):
                    # 越接近自己的天花板增益越小——100 分是永远够不到的
                    delta *= max(0.0, 1.0 - old / DIM_CEILING.get(k, 100.0))
                    # 同一类事情短时间内反复发生 → 这一条的份量打折
                    delta *= heat
                # 每日收益上限：他今天还能让她往这个方向涨多少
                if delta > 0 and k in DAILY_GAIN_CAP:
                    delta = self._clip_daily_gain(k, delta)
                    if delta <= 0:
                        continue
                new = clamp(old + delta)
                drives[k] = new
                applied[k] = applied.get(k, 0.0) + (new - old)
        return applied

    def _praise_rows(self, speaker_key: str) -> list[float]:
        """这个说话人最近 30 分钟夸过几次（顺手把过期/超量的清掉）。"""
        st = self.state
        book = st.get("praise_recent")
        if not isinstance(book, dict):
            book = {}
            st["praise_recent"] = book
        key = speaker_key or "owner"
        now = time.time()
        rows: list[float] = []
        for t in book.get(key) or []:
            try:
                ts = float(t)
            except (TypeError, ValueError):
                continue
            if now - ts <= PRAISE_FATIGUE_WINDOW_SEC:
                rows.append(ts)
        if rows:
            book[key] = rows[-PRAISE_FATIGUE_KEEP:]
        else:
            book.pop(key, None)
        # 群友很多时桶不能无限长：只留最近 20 个人
        if len(book) > 20:
            stale = sorted(
                book.items(),
                key=lambda kv: float(max(kv[1]) if kv[1] else 0.0),
            )[: len(book) - 20]
            for stale_key, _ in stale:
                book.pop(stale_key, None)
        return rows

    def _has_pending_praise(self) -> bool:
        """她此刻是不是正惦记着被夸（想被夸的念头还没被满足）。"""
        for t in self.state.get("thoughts") or []:
            if (
                isinstance(t, dict)
                and t.get("pending", True)
                and str(t.get("kind") or "") == "praise"
            ):
                return True
        return False

    def _praise_event(self, tier: str, speaker_key: str = "") -> str:
        """按"最近被同一个人夸了几次"决定这次是夸、听腻了、还是夸过头了，并记账。

        只统计真的在夸她的话；日常档里由"抱抱/想你/辛苦了"映射出来的
        praise 不走这里，所以抱她几次不会让她"听腻夸奖"。
        """
        if not tier:
            return ""
        if not bool(self._cfg("perception.praise_fatigue", True)):
            return tier
        st = self.state
        rows = self._praise_rows(speaker_key)
        # 她正惦记着被夸：第一句照常算，别出现"刚撒娇要夸、一夸就嫌烦"
        craving = self._has_pending_praise()
        n = len(rows) + 1
        key = speaker_key or "owner"
        book = st.get("praise_recent")
        if not isinstance(book, dict):
            book = {}
            st["praise_recent"] = book
        book[key] = (rows + [time.time()])[-PRAISE_FATIGUE_KEEP:]
        if craving and n == 1:
            return tier
        if n >= PRAISE_FATIGUE_LEVEL2:
            return "praise_bored"
        if n >= PRAISE_FATIGUE_LEVEL1:
            return "praise_tired"
        return tier

    def _analyze_user_text(
        self, text: str, mode: str | None = None, speaker_key: str = ""
    ) -> list[str]:
        """返回本轮应触发的事件名列表（按优先级只取最重要的几个）。

        `mode` 是"对当前说话人"的有效档位：群友模式里 A 惹了她，
        B 说话时传进来的不是 angry，而是 wronged。默认才回退到全局。
        "敷衍式哄"分两种，必须分开处理：
          - 既哄又敷衍：同一句里既有哄的词、又有敷衍的词 → fake_comfort，
            哄作废，还要扣 blame
          - 只有敷衍、没有哄的意思：那不算"哄"，只是不耐烦，交给下面的责怪阶梯
        改之前两者都走 fake_comfort，导致"烦死了，行了别闹"被从轻发落（+10 而非 +40）。
        """
        events: list[str] = []
        t, had_forward = _strip_forwarded_text(text or "")
        st = self.state
        mode = mode or mode_of(float(st.get("blame_pressure", 0.0)))
        # 含蓄夸奖（"小棉袄""贴心""真乖"）是否算数：默认算，可在面板里关掉
        soft_praise_on = bool(self._cfg("perception.praise_soft", True))

        if not t:
            return ["user_msg"] if had_forward else events

        # 1) 敷衍式哄（只在委屈以上才成立）
        dismissive_only = False
        if mode in (MODE_WRONGED, MODE_ANGRY, MODE_AFRAID, MODE_SHUT) and _hits_fake(t):
            if _has_comfort_kw(_clean_comfort_text(t)):
                # 嘴上在哄，语气却在打发 → 哄的进度作废
                events.append("fake_comfort")
                st["comfort_streak"] = 0
                st["account_streak"] = 0
                return events
            # 只是不耐烦，并没有哄的意思：先记下，等责怪阶梯判完再说
            dismissive_only = True

        # 2) 责怪三档。判定都走带过滤的 helper：
        #    "今天烦死了""滚去睡""这个没用""笨蛋" 不再被记成骂她。
        #    先摘掉“谁骂你笨/他欺负你”这种替她出头的从句，避免把
        #    “谁骂你笨，就骂他杂鱼”里的“你笨”当成她在被骂。
        blame_text = _strip_defense(_strip_third_party(t))
        if _hits_blame_hard(blame_text):
            events.append("blame_hard")
        elif _hits_blame_mid(blame_text):
            events.append("blame_mid")
        elif _hits_blame_mild(blame_text):
            events.append("blame_mild")

        # 2.5) 纯敷衍、又不构成明确责怪：
        #    - 生气/害怕/回避档：仍按最轻一档记，不能白说
        #    - 委屈档：只算"不耐烦"——清掉哄的进度、加一点压力，
        #      但不往责怪上再叠。否则一句"随便你"就能把 40 推到 50，
        #      心结越滚越大，而用户根本找不到"谁骂她了"。
        if not events and dismissive_only:
            st["comfort_streak"] = 0
            st["account_streak"] = 0
            if mode in (MODE_ANGRY, MODE_AFRAID, MODE_SHUT):
                events.append("blame_mild")
            else:
                events.append("dismissive")

        # 3) 道歉：即便在平静时也让她软一下，同时算一次"哄"和"交代"的进度
        if not events and any(k in t for k in KW_APOLOGY):
            events.append("apology")
            st["comfort_streak"] = int(st.get("comfort_streak", 0)) + 1
            st["account_streak"] = int(st.get("account_streak", 0)) + 1

        # 3.2) 说清楚：不是"哄"，而是解释原因/当时的想法。
        #     生气档只认这个和道歉；普通抱抱/乖不算（见 `_consume_comfort`）。
        #     只在已经有责怪时才算，平静时"我刚才在忙"仍按普通说话。
        if not events and mode != MODE_CALM and _hits_explain(t):
            events.append("explain")
            st["comfort_streak"] = int(st.get("comfort_streak", 0)) + 1
            st["account_streak"] = int(st.get("account_streak", 0)) + 1

        # 3.4) 含蓄夸奖：以前"小棉袄""贴心""真乖"不在 KW_PRAISE 里，
        #      直接掉进普通说话——等于白夸。放在哄之前判，是因为"乖"在
        #      KW_COMFORT 里，不先判就会被"哄"吃掉（委屈档尤其明显）。
        if not events and _hits_praise(t, soft_praise_on) == "praise_soft":
            events.append(self._praise_event("praise_soft", speaker_key))

        # 3.5) 真诚哄 / 日常亲昵 / 日常安抚（平静但还有残留冤枉时仍算哄）
        #      "你不乖""不想贴贴""别摸头" 不能误算；"抱抱我"留给下面的 seeking 讨抱让路。
        if not events and _hits_comfort(t):
            # "乖，别闹了""乖，别哭了"是在哄小孩，不是日常亲昵/安抚
            coax = "乖" in t and any(k in t for k in PRAISE_SOFT_COMFORT)
            if coax:
                events.append("comfort")
            elif mode != MODE_CALM or float(st.get("blame_pressure", 0.0)) > 0.5:
                events.append("comfort")
                # 生气档普通哄不算进度；也不要把"抱抱"偷偷攒到
                # 之后褪成委屈时再用——那时她已经被哄过一次却没消气。
                if mode != MODE_ANGRY:
                    st["comfort_streak"] = int(st.get("comfort_streak", 0)) + 1
            elif _hits_affection(t):
                events.append("affection")
            else:
                events.append("care")

        # 4) 普通 / 分享 / 道晚安 / 求助 / 夸奖 / 逗她 / 求安慰
        praise_tier = _hits_praise(t, soft_praise_on)
        if not events:
            if "[图片]" in t or any(k in t for k in KW_SHARE):
                events.append("share")
            elif _hits_goodnight(t):
                events.append("goodnight")
            elif any(k in t for k in KW_REQUEST):
                events.append("request")
            elif praise_tier:
                events.append(self._praise_event(praise_tier, speaker_key))
            elif any(k in t for k in KW_TEASE):
                events.append("tease")
            elif _hits_seek(t):
                events.append("seeking")
            else:
                events.append("user_msg")

        return events

    def _consume_comfort(
        self, weight: float = 1.0, mode_before: str | None = None,
    ) -> None:
        """把'真哄'转成 blame 恢复进度（群里哄只能哄回来一部分）。

        生气档是例外：只认道歉 / 说清楚，普通"抱抱""乖"不算。
        `mode_before` 是这一轮处理事件**之前**的档位——道歉本身带 −6 责怪，
        可能先把 55 推到 49（委屈），不能因此改用委屈的 −30 结算。
        """
        st = self.state
        blame = float(st.get("blame_pressure", 0.0))
        mode = mode_of(blame)
        rule_mode = MODE_ANGRY if mode_before == MODE_ANGRY else mode
        if rule_mode == MODE_CALM and blame <= 0.5:
            st["comfort_streak"] = 0
            st["account_streak"] = 0
            return
        need = RECOVERY_ROUNDS.get(rule_mode, 1)
        streak_key = "account_streak" if rule_mode == MODE_ANGRY else "comfort_streak"
        streak = int(st.get(streak_key, 0))
        if streak < need:
            if rule_mode == MODE_ANGRY:
                # 普通哄不算进度，也不要把旧进度留到褪成委屈后突然生效
                st["comfort_streak"] = 0
                self._dbg(
                    "还在生气：只哄不够，要道歉或说清楚（%s/%s）",
                    streak, need,
                )
            else:
                self._dbg("哄的进度 %s/%s，先不扣", streak, need)
            return
        # 中间夹了责怪 → 进度已经在 _analyze 里被清零
        st["blame_pressure"] = clamp(
            blame - RECOVERY.get(rule_mode, 20.0) * weight
        )
        st["comfort_streak"] = 0
        st["account_streak"] = 0
        st["mode"] = mode_of(float(st.get("blame_pressure", 0.0)))
        if float(st.get("blame_pressure", 0.0)) < BLAME_FLOOR:
            # 哄下来了，旧账翻篇
            st["mind_knot"] = False
        self._dbg(
            "%s生效，blame → %.0f (%s)",
            "道歉/说清楚" if rule_mode == MODE_ANGRY else "真哄",
            st["blame_pressure"], st["mode"],
        )

    def _decay_drives(self, n: int) -> None:
        drives = self.state["drives"]
        for k, base in BASELINE.items():
            cur = float(drives.get(k, base))
            rate = DECAY_RATE[k]
            if n == 1:
                drives[k] = cur + (base - cur) * rate
            else:
                drives[k] = base + (cur - base) * (1.0 - rate) ** n

    def _fade_blame(self) -> None:
        st = self.state
        # 4) 责怪压力：没人哄就慢慢褪（但止于心结）
        blame = float(st.get("blame_pressure", 0.0))
        if blame > 0:
            since = time.time() - float(st.get("blame_noticed_ts", 0) or 0)
            if st.get("blame_noticed_ts") and since >= 6 * 3600:
                steps = int(since // (6 * 3600))
                # 心结：只有"真越过 40"才算（单个 blame_hard 正好 40 不算），
                # 一旦越过就钉在 40。之前写成 `blame > 40` 才夹，
                # 40 这一档会走 else 继续往下掉（41→40→32→24），
                # 面板却还写着"心结不会自己掉"——两边对不上。
                pinned = bool(st.get("mind_knot")) or blame > BLAME_FLOOR
                if pinned and blame >= BLAME_FLOOR:
                    blame = max(BLAME_FLOOR, blame - BLAME_FADE_PER_6H * steps)
                    st["mind_knot"] = True
                else:
                    blame = max(0.0, blame - BLAME_FADE_PER_6H * steps)
                st["blame_noticed_ts"] = time.time()
            st["blame_pressure"] = clamp(blame)
