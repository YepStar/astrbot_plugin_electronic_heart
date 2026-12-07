"""Password gate for viewing the private diary in the dashboard."""
from __future__ import annotations

import asyncio
import hashlib
import secrets
import time

from .state import State


class RetryLater(Exception):
    pass


class InvalidPassword(Exception):
    pass


def _digest(password: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), 600_000).hex()


class DiaryVault:
    def __init__(self, path):
        self.credentials = State(path)
        self.lock = asyncio.Lock()
        self.failures: dict[tuple[str, str], tuple[int, float]] = {}

    def configured(self, persona, origin):
        return bool(self.credentials.profile(persona, origin))

    async def open(self, persona, origin, password, *, create=False, replacement=None):
        if not isinstance(password, str) or not 6 <= len(password) <= 80 or not password.strip():
            raise ValueError("日记密码须为 6–80 个字符")
        if replacement is not None and (
            not isinstance(replacement, str) or not 6 <= len(replacement) <= 80 or not replacement.strip()
        ):
            raise ValueError("新密码须为 6–80 个字符")
        if create and replacement is not None:
            raise ValueError("请分别设置或更改日记密码")

        key = persona, origin
        async with self.lock:
            credential = self.credentials.profile(*key)
            if create and credential:
                raise FileExistsError("此日记已有密码，请使用原密码解锁")
            if not create and not credential:
                raise FileNotFoundError("请先设置日记密码")
            if credential:
                count, last = self.failures.get(key, (0, 0.0))
                now = time.monotonic()
                if now - last >= 120:
                    count = 0
                if count >= 5:
                    raise RetryLater("尝试次数过多，请等待两分钟后重试")
                digest = await asyncio.to_thread(_digest, password, credential["salt"])
                if not secrets.compare_digest(digest, credential["digest"]):
                    self.failures[key] = count + 1, now
                    raise InvalidPassword("日记密码不正确")
            if create or replacement is not None:
                salt = secrets.token_hex(16)
                new = {"salt": salt, "digest": await asyncio.to_thread(_digest, replacement or password, salt)}
                row = self.credentials.profile(*key, create=True)
                previous = dict(row)
                row.update(new)
                try:
                    self.credentials.save()
                except OSError:
                    row.clear()
                    row.update(previous)
                    raise
            self.failures.pop(key, None)
