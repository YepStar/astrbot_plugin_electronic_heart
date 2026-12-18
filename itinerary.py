"""Short-lived trip facts derived from the user's archived messages."""
import json
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import timedelta, timezone

RELATED = re.compile(r"出差|返程|回程|赶火车|赶飞机|甲方|回无锡")
DESTINATION = re.compile(r"(?:出差(?:要|是)?(?:去|到|在)|(?:去|到|在)(?=[\u4e00-\u9fff]{2,8}出差))([\u4e00-\u9fff]{2,8}?)(?=出差|大早上|一大早|坐|赶|开会|办事|[，。！？、\s]|$)")
END = re.compile(r"出差(?:已经|终于|也)?(?:结束|完了)|(?:已经|终于|刚)?回(?:到)?无锡(?:了|啦|了呀|[。！\s]|$)|(?:返程|回程)(?:已)?结束")
NEW = re.compile(r"又要出差|再次出差|下次出差|新一趟出差|换地方出差|改去")
UNCERTAIN = re.compile(r"[？?「」“”]|^(?:如果|假如|听说|他说|她说|你|对方)|还没回|没回|没有回|没结束|未结束|没出差|不出差|不用出差|等.*回|(?:要|会|打算|准备|计划|明天|想|下周|晚上|等会儿)回|(?:要|会|准备|打算|明天)结束")
DETAIL = re.compile(r"赶火车|赶飞机|高铁|早班车|返程|回程|出差.*(?:点|天|住|上班|下班)")

@dataclass
class Trip:
    destination: str = ""
    detail: str = ""
    ended: bool = False
    source: int = 0

def observe(trip, text, source=0):
    for clause in re.split(r"[\n。；！]", text):
        clause = clause.strip()
        if not clause or UNCERTAIN.search(clause):
            continue
        if END.search(clause):
            trip = Trip(ended=True, source=source)
        elif match := DESTINATION.search(clause):
            detail = clause[:100] if DETAIL.search(clause) else ""
            trip = Trip(match[1], detail, False, source)
        elif NEW.search(clause):
            trip = Trip(source=source)
        elif trip.destination and DETAIL.search(clause) and "出差" in clause:
            trip.detail = "／".join(dict.fromkeys(filter(None, (trip.detail, clause[:100]))))[-180:]
    return trip

def recall(database, cid, origin, now, current):
    """Read only a bounded window of genuine user events, including before rebases."""
    until = now.astimezone(timezone.utc).replace(tzinfo=None)
    since = until - timedelta(hours=72)
    trip = Trip()
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
        rows = db.execute("""
            SELECT e.seq, e.payload FROM conversation_events e
            JOIN conversations_v3 c ON c.id=e.conversation_ref
            WHERE c.conversation_id=? AND c.umo=? AND e.created_at>=? AND e.created_at<=?
              AND e.type='message.appended' AND json_extract(e.payload,'$.message.role')='user'
            ORDER BY e.seq DESC LIMIT 240
        """, (cid, origin, since.isoformat(" "), until.isoformat(" "))).fetchall()
    for seq, payload in reversed(rows):
        message = json.loads(payload)["message"]
        content = message.get("content")
        if isinstance(content, list):
            texts = [p.get("text", "") for p in content if p.get("type") == "text" and not p.get("_no_save")]
            content = "\n".join(t for t in texts if not t.lstrip().startswith("<system_reminder>")) if message.get("_turn_continuation") else next(iter(texts), "")
        if isinstance(content, str):
            trip = observe(trip, content, seq)
    return observe(trip, current)

def hint(trip):
    if trip.ended:
        return "用户已明确说明出差结束。不要继续把用户当作仍在出差。"
    if trip.destination:
        return (f"用户此前明确说出差去{trip.destination}，近期未见用户确认行程结束。"
                f"若本轮是在说同一趟，沿用这个地点。若明确是新行程，以新信息为准。"
                + (f"用户当时说：{trip.detail}。这段安排有时间背景，不能当作此刻正在发生。" if trip.detail else ""))
    return ""
