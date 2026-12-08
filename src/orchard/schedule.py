"""Work to do later (overnight): installs, conversions and pictures at a chosen time."""

from __future__ import annotations

import json
import secrets
import threading
import time

from orchard import config

ACTIONS = {"install": "/api/install", "convert": "/api/convert", "image": "/api/images"}
_lock = threading.Lock()


def _path():
    return config.config_dir() / "schedule.json"


def load() -> list[dict]:
    try:
        data = json.loads(_path().read_text())
    except (OSError, ValueError):
        return []
    return [d for d in data if isinstance(d, dict)] if isinstance(data, list) else []


def _save(items: list[dict]) -> None:
    _path().parent.mkdir(parents=True, exist_ok=True)
    _path().write_text(json.dumps(items, indent=1))


def add(action: str, at: float, body: dict) -> dict:
    if action not in ACTIONS:
        raise ValueError(f"action must be one of {', '.join(ACTIONS)}")
    item = {"id": secrets.token_hex(5), "action": action, "at": float(at), "body": body, "created": time.time()}
    with _lock:
        _save(load() + [item])
    return item


def cancel(item_id: str) -> bool:
    with _lock:
        items = load()
        kept = [i for i in items if i["id"] != item_id]
        _save(kept)
    return len(kept) != len(items)


def take_due(now: float | None = None) -> list[dict]:
    """Remove and return the items whose time has come."""
    now = time.time() if now is None else now
    with _lock:
        items = load()
        due = [i for i in items if i["at"] <= now]
        if due:
            _save([i for i in items if i["at"] > now])
    return due
