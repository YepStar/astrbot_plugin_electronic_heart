from __future__ import annotations

import copy
from datetime import datetime
from zoneinfo import ZoneInfo

from .expression import EVENT_LABELS, project
from .fish_heart import doubt, thought_engine
from .fish_heart.rules import (
    BASELINE, DAILY_GAIN_CAP, MODE_CN, NEGATIVE_EVENTS, PrivateEmotionRules,
    mode_of, mood_label,
)

BEIJING = ZoneInfo("Asia/Shanghai")
TICK_SECONDS = 45 * 60

TONE = {
    "calm": "依当前心情自然交流",
    "wronged": "可以坦白说有点委屈，听对方把话说完",
    "angry": "语气克制，具体说明介意什么，给解释和道歉留空间",
    "afraid": "减少猜测，轻声确认对方本轮的意思",
    "shut": "简短回应，可以表达暂时想安静",
}


class Emotion(PrivateEmotionRules):
    """Bind the upstream private-chat rules to one persona and interlocutor."""

    def __init__(self, state: dict, now: float, blocked=()):
        self.state = state
        self.now = now
        self.blocked = set(blocked)
        self.state.setdefault("drives", dict(BASELINE))
        self.state.setdefault("thoughts", [])

    def _cfg(self, key: str, default):
        return default

    def _dbg(self, *args):
        pass

    def _logical_day(self):
        return datetime.fromtimestamp(self.now, BEIJING).date().isoformat()

    def _daily_gain_cap(self, key):
        return DAILY_GAIN_CAP.get(key, 0)

    def tick(self):
        state = self.state
        prior = state.setdefault("last_tick", self.now)
        ticks = int((self.now - prior) // TICK_SECONDS)
        if ticks < 1:
            return False
        state["last_tick"] = prior + ticks * TICK_SECONDS
        self._decay_drives(min(ticks, 7 * 24 * 60 // 45))
        self._fade_blame()
        state["doubt"] = doubt.decay_doubt(state.get("doubt", 0), ticks)
        state["doubt_log"] = doubt.prune_doubt_log(state.get("doubt_log"), now_ts=self.now)
        thoughts = state["thoughts"]
        fading, dropped = thought_engine.take_expired(thoughts, now=self.now)
        for thought in fading:
            thought_engine.apply_reward(state, {"reward": thought_engine.release_effect(thought)})
        state["thoughts"] = [t for t in thoughts if t not in fading and t not in dropped]
        if not thought_engine.active_kinds(state["thoughts"], now=self.now):
            kind, weight = thought_engine.pick_kind(
                state["drives"], state.get("expectation", 0), False, exclude=("intimate",),
            )
            if kind:
                thought = thought_engine.new_thought(kind, self.now, weight)
                if thought:
                    state["thoughts"].append(thought)
        return True

    def observe(self, text: str, message_id: str):
        state = self.state
        if message_id and message_id in state.get("seen", []):
            return False
        self.tick()
        before_values = self._panel_values()
        before = mode_of(state.get("blame_pressure", 0))
        prior = copy.deepcopy(state) if self.blocked else None
        # The upstream classifier mutates repair and praise counters, so restore
        # them as well when a classified event is turned off.
        events = self._analyze_user_text(text, before)
        if any(EVENT_LABELS.get(event) in self.blocked for event in events):
            state.clear()
            state.update(prior)
            events = ["user_msg"]
        for event in events:
            self._apply_event(event)
        if any(event in NEGATIVE_EVENTS for event in events):
            state.update(blame_noticed_ts=self.now, comfort_streak=0, account_streak=0)
        elif any(event in {"apology", "explain", "comfort"} for event in events):
            self._consume_comfort(mode_before=before)
            if "apology" in events or "explain" in events:
                state["doubt"], state["doubt_log"], _ = doubt.relieve_doubt(
                    state.get("doubt", 0), state.get("doubt_log"), amount=20, now_ts=self.now,
                )
        if "fake_comfort" in events:
            state["doubt"], state["doubt_log"], _ = doubt.add_doubt(
                state.get("doubt", 0), state.get("doubt_log"), state.setdefault("doubt_meta", {}),
                delta=12, kind=doubt.KIND_CATCH, code="fake_comfort", why="安抚中夹杂敷衍",
                now_ts=self.now, private=True,
            )
        reward = thought_engine.settle(
            state["thoughts"], events, text, mode_of(state.get("blame_pressure", 0)), now=self.now,
            skip_text_kinds=("praise",) if set(events) & {"praise_bored", "praise_tired"} else (),
        )
        if reward:
            thought_engine.apply_reward(state, reward)
        deltas = {key: delta for key, value in self._panel_values().items()
                  if (delta := round(value - before_values[key], 1))}
        if deltas:
            changes = state.setdefault("panel_changes", [])
            changes.append({"at": self.now, "events": events, "deltas": deltas})
            state["panel_changes"] = changes[-30:]
        state["last_event"] = events[0] if events else ""
        state["last_inbound"] = self.now
        if message_id:
            state["seen"] = [*state.get("seen", [])[-255:], message_id]
        return True

    def _panel_values(self):
        return {**self.state["drives"], "blame": self.state.get("blame_pressure", 0),
                "expectation": self.state.get("expectation", 0), "doubt": self.state.get("doubt", 0)}

    def snapshot(self):
        state = self.state
        mode = mode_of(state.get("blame_pressure", 0))
        log = state.get("doubt_log")
        mood = mood_label(
            state["drives"], state.get("expectation", 0), state.get("doubt", 0),
            doubt.dominant_kind(log), mode, doubt.dominant_code(log),
        )
        if mode in {"afraid", "shut"} or mood in {"累了", "紧绷"}:
            preference = "quiet"
        elif mode in {"wronged", "angry"}:
            preference = "reflective"
        elif mood in {"好奇", "开心"}:
            preference = "explore"
        else:
            preference = "routine"
        return project({
            "mode": mode, "mode_label": MODE_CN[mode], "mood": mood,
            "drives": {key: round(value, 1) for key, value in state["drives"].items()},
            "activity_preference": preference,
            "updated_at": max(state.get("last_tick", 0), state.get("last_inbound", 0)),
        }, self.blocked)
