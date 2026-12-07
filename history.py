"""Use the host's existing conversation events for message chronology."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone

from .emotion import BEIJING


def message_hash(message):
    encoded = json.dumps(message, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _seconds(value):
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return (parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)).timestamp()
    except (AttributeError, TypeError, ValueError, OverflowError):
        return None


def native_timestamps(database, cid, owner, history):
    """Attach write times only when the host conversation and message are unambiguous."""
    if not database.is_file() or not history:
        return {}
    try:
        hashes = [message_hash(item) if isinstance(item, dict) else "" for item in history]
    except (TypeError, ValueError):
        return {}
    counts = Counter(hashes)
    positions = {digest: pos for pos, digest in enumerate(hashes) if digest and counts[digest] == 1}
    if not positions:
        return {}
    found, duplicates = {}, set()
    try:
        with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
            rows = db.execute(
                "SELECT e.payload, e.created_at FROM conversation_events e "
                "JOIN conversations_v3 c ON e.conversation_ref=c.id "
                "WHERE c.conversation_id=? AND c.umo=? AND e.type='message.appended'",
                (cid, owner),
            )
            for payload, created in rows:
                try:
                    raw = json.loads(payload)
                    message = raw.get("message") if isinstance(raw, dict) else None
                    if not isinstance(message, dict) or message.get("role") not in {"user", "assistant"}:
                        continue
                    pos = positions.get(message_hash(message))
                    stamp = _seconds(created)
                except (TypeError, ValueError):
                    continue
                if pos is None or stamp is None:
                    continue
                if pos in found:
                    duplicates.add(pos)
                found[pos] = stamp
    except sqlite3.Error:
        return {}
    return {pos: stamp for pos, stamp in found.items() if pos not in duplicates}


def format_stamp(when):
    return datetime.fromtimestamp(when, BEIJING).isoformat(timespec="minutes")
