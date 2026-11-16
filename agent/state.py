"""Pamti već viđene oglase da ti agent ne šalje iste dva puta."""
from __future__ import annotations

import json
import os
from datetime import date, timedelta

PATH = os.path.join(os.path.dirname(__file__), "..", "data", "seen.json")
KEEP_DAYS = 60


def load() -> dict:
    try:
        with open(PATH, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {"ids": {}, "urls": {}}


def save(state: dict) -> None:
    cutoff = (date.today() - timedelta(days=KEEP_DAYS)).isoformat()
    for k in ("ids", "urls"):
        state[k] = {x: d for x, d in state[k].items() if d >= cutoff}
    os.makedirs(os.path.dirname(PATH), exist_ok=True)
    with open(PATH, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=0, sort_keys=True)
