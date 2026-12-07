"""Connect the story extension to the private library and proactive policy."""
from __future__ import annotations

import random


def refresh_creative(profile, now, probability, fragments, *, draw=random.random):
    """Roll once for each fresh saved fragment, with a durable result."""
    stamp = now.timestamp()
    previous = profile.get("creative_share", {})
    rolled = {key: row for key, row in previous.get("rolled", {}).items()
              if 0 <= stamp - row["at"] <= 7 * 86400}
    selected = []
    if probability > 0:
        for row in fragments:
            if not 0 <= stamp - row["at"] <= 86400:
                continue
            ident = row["id"]
            if ident not in rolled:
                rolled[ident] = {"at": stamp, "offered": draw() < probability}
            if rolled[ident]["offered"]:
                selected.append(row)
    update = {"rolled": dict(list(rolled.items())[-200:]), "offers": selected[:20]}
    if update == previous or not previous and not rolled and not selected:
        return False
    profile["creative_share"] = update
    return True
