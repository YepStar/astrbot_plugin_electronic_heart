"""Per-persona controls for mood, interaction state and expression events."""
from .fish_heart import doubt
from .fish_heart.rules import MODE_CN

MOODS = (
    "平常", "紧绷", "累了", "着急", "黏人", "想亲近", "开心", "走神", "好奇",
    *doubt.KIND_MOOD_CN.values(), *doubt.KIND_MOOD_HIGH_CN.values(), *doubt.CODE_MOOD_CN.values(),
)
EVENT_LABELS = {
    "fake_comfort": "敷衍", "dismissive": "不耐烦",
    "praise_tired": "夸奖疲劳", "praise_bored": "对夸奖厌烦",
}
LEGACY_LABELS = ("回避", "受伤", "放松", "活泼", "温暖", "亲近", "爱意")
LABELS = tuple(dict.fromkeys((*MODE_CN.values(), *MOODS, *EVENT_LABELS.values(), *LEGACY_LABELS)))
INDIRECT_LABELS = {"敷衍": {"不耐烦"}, "夸奖疲劳": {"对夸奖厌烦"}}


def disabled(config):
    blocked = {label for label in LABELS if config.get(label, True) is False}
    for label in tuple(blocked):
        blocked.update(INDIRECT_LABELS.get(label, ()))
    return blocked


def project(snapshot, blocked):
    result = dict(snapshot)
    if result["mode_label"] in blocked:
        result.update(mode="calm", mode_label="" if "日常" in blocked else "日常",
                      activity_preference="routine")
    if result["mood"] in blocked:
        result.update(mood="" if "平常" in blocked else "平常")
        if result["mode"] == "calm":
            result["activity_preference"] = "routine"
    return result


def instruction(blocked):
    if not blocked:
        return ""
    return "本轮禁止让角色表现出这些已禁用情绪或相近态度：" + "、".join(sorted(blocked)) + "。用户提及的事实仍可正常回答。"
