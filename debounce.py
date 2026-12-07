"""Coalesce consecutive plain-text messages before the normal private pipeline."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field


@dataclass
class Batch:
    started: float
    parts: list[str] = field(default_factory=list)
    changed: asyncio.Event = field(default_factory=asyncio.Event)
    sequence: int = 0


class TextDebounce:
    def __init__(self):
        self.batches = {}

    def flush(self, key):
        batch = self.batches.pop(key, None)
        if batch:
            batch.changed.set()

    def clear(self):
        for key in tuple(self.batches):
            self.flush(key)

    async def add(self, key, text, delay, maximum, limit):
        loop = asyncio.get_running_loop()
        now = loop.time()
        batch = self.batches.setdefault(key, Batch(now))
        batch.changed.set()
        batch.changed = asyncio.Event()
        batch.parts.append(text)
        batch.sequence += 1
        ticket = batch.sequence
        try:
            remaining = min(batch.started + maximum, now + delay) - now
            if len(batch.parts) < limit and remaining > 0:
                try:
                    await asyncio.wait_for(batch.changed.wait(), remaining)
                except asyncio.TimeoutError:
                    pass
            if ticket != batch.sequence:
                return None
            return "\n".join(batch.parts)
        finally:
            if ticket == batch.sequence and self.batches.get(key) is batch:
                self.batches.pop(key)
