"""Downloads and copies in progress, written down so they survive a restart."""

from __future__ import annotations

import json
import threading

from orchard import config

_lock = threading.Lock()


def _path():
    return config.config_dir() / "pending-jobs.json"


def load() -> list[dict]:
    try:
        data = json.loads(_path().read_text())
    except (OSError, ValueError):
        return []
    return [d for d in data if isinstance(d, dict)] if isinstance(data, list) else []


def _save(items: list[dict]) -> None:
    _path().parent.mkdir(parents=True, exist_ok=True)
    _path().write_text(json.dumps(items, indent=1))


def add(item: dict) -> None:
    with _lock:
        _save([i for i in load() if i.get("incoming") != item["incoming"]] + [item])


def done(incoming: str) -> None:
    with _lock:
        _save([i for i in load() if i.get("incoming") != incoming])
