"""Optional fictional cycle for the configured persona, using Beijing calendar days."""

from __future__ import annotations
from datetime import date

PHASES = (
    ("月经期", 5, -12, "今天体力偏低，可以把弹性活动安排得轻松一点。"),
    ("卵泡期", 5, 0, "按当下的心情和精力安排活动。"),
    ("排卵前期", 3, 8, "今天精力较充足，有余力时可多做些感兴趣的事。"),
    ("排卵期", 1, 9, "今天精力较充足，依照实际心情表达。"),
    ("黄体期", 8, 5, "按当前精力和已有安排决定节奏。"),
    ("经前期", 6, -8, "情绪感受可能稍敏锐，可以给自己留些休息时间。"),
)


def phase_at(settings: dict, day: date):
    if not settings.get("enabled"):
        return None
    anchor = date.fromisoformat(settings.get("anchor", ""))
    days = (day - anchor).days
    if days < 0:
        return None
    offset = days % sum(phase[1] for phase in PHASES)
    for name, duration, energy, guidance in PHASES:
        if offset < duration:
            return {"phase": name, "energy_delta": energy, "guidance": guidance}
        offset -= duration
    return None


def with_cycle(snapshot: dict, cycle: dict | None):
    if not cycle:
        return snapshot
    fatigue = snapshot["drives"]["fatigue"] - cycle["energy_delta"]
    # Apply once as an effective scheduling bias. Keep event-based emotion
    # values intact so repeated reads cannot accumulate a cycle adjustment.
    if fatigue >= 65 and cycle["energy_delta"] < 0:
        result = {**snapshot, "activity_preference": "quiet"}
        if snapshot.get("mode") == "calm" and snapshot.get("mood") not in {"着急", "紧绷"}:
            result["mood"] = "累了"
        return result
    return snapshot
