from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable

from .temporal import repair_daypart

ACTION_PREFIX = re.compile(r"^(「[^」\n]+」)")
USER_REFERENCE = re.compile(r"(?<!其)他(?!们|人|方)")
PRIVATE_TAG = re.compile(r"</?(?:pc_tts|tts|voice)(?:\s[^<>]*)?>", re.IGNORECASE)


def replace_reply_text(chain, plain, original, revised):
    """Replace the complete text block while keeping surrounding media in order."""
    indices = [index for index, part in enumerate(chain) if isinstance(part, plain)]
    if not indices:
        return None
    start, end = indices[0], indices[-1] + 1
    if end - start != len(indices):
        return None
    texts = [chain[index].text for index in indices]
    if original.strip() not in ("".join(texts).strip(), "\n".join(texts).strip()):
        return None
    return [*chain[:start], plain(revised), *chain[end:]]


def segments(text, now):
    result = []
    for line in PRIVATE_TAG.sub("", text).splitlines():
        line = line.strip()
        # A marked action at the start of a line can be followed by dialogue.
        # Inline quotations inside a spoken sentence remain part of that sentence.
        while action := ACTION_PREFIX.match(line):
            result.append((True, action[1]))
            line = line[action.end():].lstrip()
        if line:
            result.append((False, repair_daypart(line, now)))
    return result


def classified(block, items):
    """Accept only an ordered, complete partition of the original block."""
    if not isinstance(items, list) or not 1 <= len(items) <= 20:
        raise ValueError("Missing narration segments")
    remaining = block.strip()
    result = []
    for row in items:
        if not isinstance(row, dict) or row.get("kind") not in ("action", "speech"):
            raise ValueError("Invalid narration segment")
        text = row.get("text")
        if not isinstance(text, str) or not (text := text.strip()) or not remaining.startswith(text):
            raise ValueError("Narration classifier changed the text")
        remaining = remaining[len(text):].lstrip()
        action = row["kind"] == "action"
        if action and not (text.startswith("「") and text.endswith("」")):
            text = f"「{text}」"
        result.append((action, text))
    if remaining:
        raise ValueError("Narration classifier omitted text")
    return result


async def address_action_recipient(pieces, identify):
    """Rewrite only action occurrences identified as the current interlocutor."""
    snippets = []
    for index, (action, value) in enumerate(pieces):
        if action and (matches := list(USER_REFERENCE.finditer(value))):
            snippets.append((index, value, matches))
    if not snippets:
        return pieces
    payload = [{"action": value, "occurrences": [
        {"index": number, "context": value[max(0, match.start()-12):match.end()+12]}
        for number, match in enumerate(matches)
    ]} for _, value, matches in snippets]
    try:
        response = await asyncio.wait_for(identify(payload), 12)
    except Exception:
        response = {}
    if not isinstance(response, dict):
        response = {}
    groups = response.get("user_refs")
    others = response.get("other_refs")
    output = list(pieces)
    for number, (index, value, matches) in enumerate(snippets):
        selected = groups[number] if isinstance(groups, list) and len(groups) == len(snippets) else []
        separate = others[number] if isinstance(others, list) and len(others) == len(snippets) else {}
        # A third-person reference is allowed only with a concrete antecedent
        # copied from this action. Unresolved action text is withheld.
        valid = set(range(len(matches)))
        user = {item for item in selected if type(item) is int and item in valid} if isinstance(selected, list) else set()
        third = {i for i in valid - user if isinstance(separate, dict)
                 and isinstance(name := separate.get(str(i)), str)
                 and re.fullmatch(r"[\u3400-\u9fffA-Za-z]{2,16}", name)
                 and not re.search("他|她|你|本轮|用户|对方|自己|这个|那个人", name)
                 and re.search(re.escape(name) + r"(?:的|说|问|正|在|也|先|又|把|接过|走|伸|坐|[，。、])",
                               value[1:matches[i].start()])}
        if user | third != valid:
            output[index] = None
            continue
        offsets = {matches[i].start() for i in user}
        output[index] = (True, "".join("你" if offset in offsets else char for offset, char in enumerate(value)))
    return [part for part in output if part is not None]


async def render(text, now, make_plain, make_record, synthesize: Callable[[str], Awaitable[str]] | None,
                 translate=None, *, classify=None, identify=None):
    pieces = segments(text, now)
    if classify and any(not action for action, _ in pieces):
        blocks = [value for action, value in pieces if not action]
        try:
            if sum(map(len, blocks)) > 2800 or len(blocks) > 20:
                raise ValueError("Reply exceeds narration classification limit")
            payload = await asyncio.wait_for(classify(blocks), 10)
            groups = payload.get("blocks")
            if not isinstance(groups, list) or len(groups) != len(blocks):
                raise ValueError("Missing narration blocks")
            groups = iter([classified(block, items) for block, items in zip(blocks, groups)])
            pieces = [part for action, value in pieces
                      for part in ([(action, value)] if action else next(groups))]
        except Exception:
            synthesize = None
            if identify:
                pieces = [(action, value if action else re.sub(
                    r"「[^」\n]*他[^」\n]*」", "", value).strip())
                    for action, value in pieces]
                pieces = [(action, value) for action, value in pieces if value]
    if identify:
        pieces = await address_action_recipient(pieces, identify)
    result = []
    for action, segment in pieces:
        if action or synthesize is None:
            result.append(make_plain(segment))
            continue
        try:
            audio = await asyncio.wait_for(synthesize(segment), 45)
            if audio:
                result.append(make_record(audio, text=segment))
                if translate:
                    try:
                        translation = await translate(segment)
                    except Exception:
                        translation = ""
                    if translation:
                        result.append(make_plain(translation))
                continue
        except Exception:
            pass
        result.append(make_plain(segment))
    return result
