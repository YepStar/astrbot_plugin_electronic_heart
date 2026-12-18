from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path

SAFE_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")


def _selected_sources(raw: str):
    sources = {}
    for value in re.split(r"[,，\s]+", raw)[:80]:
        parts = value.split(":")
        if len(parts) == 2 and parts[0] == "kb" and SAFE_ID.fullmatch(parts[1]):
            sources[parts[1]] = None
        elif len(parts) == 3 and parts[0] == "doc" and all(SAFE_ID.fullmatch(p) for p in parts[1:]):
            documents = sources.setdefault(parts[1], set())
            if documents is not None:
                documents.add(parts[2])
    return sources


def knowledge_context(root: Path, sources: str, query: str):
    """Local, read-only access to explicitly selected AstrBot knowledge."""
    query = str(query)[:500].casefold()
    terms = set(re.findall(r"[a-z0-9]{2,}", query))
    for phrase in re.findall(r"[\u4e00-\u9fff]{2,}", query):
        if len(phrase) == 2 and query.strip() == phrase:
            terms.add(phrase)
        else:
            terms.update(phrase[i:i + 3] for i in range(len(phrase) - 2))
    if not terms:
        return ""
    chunks = []
    for kb_id, documents in _selected_sources(sources).items():
        path = (root / kb_id / "doc.db").resolve()
        if not path.is_relative_to(root.resolve()) or not path.is_file():
            continue
        try:
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
                if documents is None:
                    rows = db.execute("SELECT substr(text, 1, 500), metadata FROM documents ORDER BY id LIMIT 800")
                else:
                    args = sorted(documents)
                    params = ",".join("?" for _ in args)
                    rows = db.execute(
                        "SELECT substr(text, 1, 500), metadata FROM documents WHERE json_valid(metadata) "
                        f"AND json_extract(metadata, '$.kb_doc_id') IN ({params}) ORDER BY id LIMIT 800", args,
                    )
                for body, metadata in rows:
                    if not isinstance(body, str) or not body.strip():
                        continue
                    data = json.loads(metadata) if metadata and documents is not None else {}
                    if documents is None or isinstance(data, dict) and data.get("kb_doc_id") in documents:
                        chunks.append(body.strip())
        except (sqlite3.Error, ValueError):
            continue
    ranked = [(sum(term in body.casefold() for term in terms), body) for body in dict.fromkeys(chunks)]
    ranked.sort(key=lambda item: -item[0])
    return "\n".join(body for score, body in ranked[:5] if score)[:2000]


def world_context(config: dict, knowledge: str):
    sections = (
        ("当前人格补充资料", config.get("character")),
        ("世界观与生活约束", config.get("world")),
        ("主要用户资料", config.get("owner")),
        ("世界观转写规则", config.get("adaptation")),
        ("所选知识库资料（仅作背景参考）", knowledge),
    )
    return "\n".join(f"{title}：{str(value).strip()[:5000]}" for title, value in sections if value)
