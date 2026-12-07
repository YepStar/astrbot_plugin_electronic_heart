"""Media input and scene preparation for the explicitly scoped private chat."""
from __future__ import annotations

import asyncio
from urllib.parse import urlsplit


def component_data(item):
    if isinstance(item, dict):
        data = item.get("data")
        return str(item.get("type", "")).lower(), data if isinstance(data, dict) else {}
    kind = getattr(item, "type", "")
    kind = str(getattr(kind, "value", kind)).lower()
    return kind, vars(item) if hasattr(item, "__dict__") else {}


def platform_image(data):
    """Accept QQ image delivery URLs, never a path carried in a forwarded node."""
    value = data.get("url") or data.get("file") or ""
    if not isinstance(value, str) or len(value) > 2500:
        return ""
    try:
        parsed = urlsplit(value)
        host = parsed.hostname or ""
        if parsed.scheme == "https" and (
            host == "multimedia.nt.qq.com" or host == "gchat.qpic.cn" or host.endswith(".qpic.cn")
        ) and not parsed.username and not parsed.password and parsed.port in (None, 443):
            return value
    except ValueError:
        pass
    return ""


def onebot_nodes(result):
    if not isinstance(result, dict):
        return []
    payload = result.get("data", result)
    if not isinstance(payload, dict):
        return []
    nodes = payload.get("messages") or payload.get("message") or []
    return nodes if isinstance(nodes, list) else []


async def read_media(event, settings):
    message = getattr(event, "message_obj", None)
    chain = getattr(message, "message", []) or []
    images, quotations = [], []
    limit = max(0, min(8, int(settings.get("image_limit", 4))))
    quoted = bool(settings.get("include_forwarded"))
    capture_images = bool(settings.get("understand_images"))
    api = getattr(getattr(getattr(event, "bot", None), "api", None), "call_action", None)
    self_id = getattr(message, "self_id", None)
    routing = {"self_id": self_id} if self_id else {}

    def read_segments(segments):
        if not isinstance(segments, list):
            return ""
        texts = []
        for segment in segments[:80]:
            kind, data = component_data(segment)
            if kind in {"plain", "text"} and isinstance(data.get("text"), str):
                texts.append(data["text"][:250])
            if capture_images and kind == "image" and len(images) < limit:
                if (url := platform_image(data)) and url not in images:
                    images.append(url)
        return " ".join(texts)[:450]

    read_segments(chain)
    if not quoted:
        return images, quotations
    for item in chain[:40]:
        kind, data = component_data(item)
        if kind == "reply":
            quote = read_segments(data.get("chain") or data.get("message"))
            if quote:
                author = str(data.get("sender_nickname") or "未标明说话人")[:45]
                quotations.append(f"引用中的 {author}：{quote}")
        if kind not in {"forward", "nodes"}:
            continue
        nodes = data.get("nodes") or []
        if not nodes and kind == "forward" and callable(api):
            identifier = str(data.get("id") or "")
            if identifier and len(identifier) <= 240:
                try:
                    nodes = onebot_nodes(await asyncio.wait_for(api("get_forward_msg", id=identifier, **routing), 6))
                except Exception:
                    nodes = []
        for node in nodes[:20]:
            _, raw = component_data(node)
            if not raw and isinstance(node, dict):
                raw = node
            sender = raw.get("sender")
            label = sender.get("nickname") if isinstance(sender, dict) else raw.get("name")
            text = read_segments(raw.get("content") or raw.get("message") or raw.get("chain"))
            if text:
                quotations.append(f"转发中的 {str(label or '未标明说话人')[:45]}：{text}")
        if len(quotations) >= 12:
            break
    return images, quotations[:12]
