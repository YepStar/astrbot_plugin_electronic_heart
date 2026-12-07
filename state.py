from __future__ import annotations

import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile


class State:
    def __init__(self, path: Path):
        self.path = path
        try:
            self.data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            self.data = {"version": 1, "profiles": {}}
        if not isinstance(self.data, dict) or self.data.get("version") != 1:
            raise ValueError("Unsupported electronic heart state version")
        if not isinstance(self.data.get("profiles"), dict):
            raise ValueError("Invalid electronic heart profiles")

    def profile(self, persona: str, origin: str, *, create=False):
        key = json.dumps([persona, origin], ensure_ascii=False)
        if create:
            return self.data["profiles"].setdefault(key, {})
        return self.data["profiles"].get(key)

    def save(self):
        atomic_json(self.path, self.data)


def atomic_json(path: Path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with NamedTemporaryFile(
            dir=path.parent, prefix=".heart-", mode="w", encoding="utf-8", delete=False,
        ) as output:
            temp = Path(output.name)
            json.dump(payload, output, ensure_ascii=False, allow_nan=False, indent=2)
            output.flush()
            os.fsync(output.fileno())
        temp.replace(path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
