import asyncio
from datetime import datetime
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

import pytest
from astrbot.api.message_components import Plain

from .emotion import BEIJING
from .main import ElectronicHeart
from .memo import notes, wakeup_due
from .runtime import eligible_source
from .state import State

PHRASE = "那你明天7点记得喊我起床呀"
NOW = datetime(2026, 12, 22, 21, 18, tzinfo=BEIJING)
DUE = datetime(2026, 12, 23, 7, 0, tzinfo=BEIJING)
SETTINGS = {"enabled": True, "reminder_candidate": True, "start_hour": 9, "end_hour": 23}


class Event:
    message_str = PHRASE
    message_obj = NS(message_id="qq-reminder-test")

    def __init__(self):
        self.stopped = False

    def get_messages(self):
        return [Plain(self.message_str)]

    def get_platform_name(self):
        return "aiocqhttp"

    def is_stopped(self):
        return self.stopped

    def stop_event(self):
        self.stopped = True

    def plain_result(self, text):
        return text


@pytest.mark.asyncio
@pytest.mark.parametrize("write_failure", [False, True])
async def test_original_phrase_creates_one_persisted_qq_reminder(tmp_path, write_failure):
    path = tmp_path / "state.json"
    host = NS(generation=0, accepts_event=AsyncMock(return_value=True), lock=asyncio.Lock(),
              runtime=NS(proactive_settings=lambda: SETTINGS), origin="qq:FriendMessage:1",
              persona="cold-moon", store=State(path))
    if write_failure:
        host.store.save = lambda: (_ for _ in ()).throw(OSError("disk unavailable"))
    with patch(ElectronicHeart.__module__ + ".datetime") as clock:
        clock.now.return_value = NOW
        clock.fromtimestamp.side_effect = datetime.fromtimestamp
        replies = [reply async for reply in ElectronicHeart.create_wakeup_reminder(host, Event())]
        if not write_failure:
            repeated = [reply async for reply in ElectronicHeart.create_wakeup_reminder(host, Event())]
            assert repeated == replies
    if write_failure:
        assert replies == ["这次没能把提醒存下来，没设上。"]
        assert not notes(host.store.profile(host.persona, host.origin))
        assert not path.exists()
        return
    saved = State(path).profile(host.persona, host.origin)
    row, = notes(saved)
    assert row["due_at"] == DUE.timestamp() and row["repeat"] == "none"
    assert row["remind_enabled"] and row["content"] == PHRASE
    assert replies == ["好呀，明早七点叫你起床。"]
    assert not eligible_source(saved, NOW, SETTINGS, reminder_only=True)
    assert eligible_source(saved, DUE, SETTINGS, reminder_only=True)["note_id"] == row["id"]
    saved["proactive_receipts"] = [{"source_key": ["reminder", f"{row['id']}:{row['due_at']}"]}]
    assert not eligible_source(saved, DUE, SETTINGS, reminder_only=True)


def test_quoted_negated_and_untimed_wakeup_text_do_not_create_reminders():
    assert wakeup_due("比如说「明天7点喊我起床」", NOW) is None
    assert wakeup_due("明天7点不要喊我起床", NOW) is None
    assert wakeup_due("记得喊我起床呀", NOW) is None
    assert wakeup_due("请你后天早上七点半提醒我起床", NOW) == datetime(2026, 12, 24, 7, 30, tzinfo=BEIJING)
