"""Measured speed of each model on this Mac (tokens per second), kept between restarts."""

from __future__ import annotations

import json
import threading

from orchard import config

_lock = threading.Lock()


def _path():
    return config.config_dir() / "speeds.json"


def speeds() -> dict[str, int]:
    try:
        data = json.loads(_path().read_text())
    except (OSError, ValueError):
        return {}
    return {k: int(v) for k, v in data.items() if isinstance(v, (int, float))} if isinstance(data, dict) else {}


def record(name: str, tokens_per_second: float | None) -> None:
    if not tokens_per_second or tokens_per_second <= 0:
        return
    with _lock:
        data = speeds()
        data[name] = round(tokens_per_second)
        _path().parent.mkdir(parents=True, exist_ok=True)
        _path().write_text(json.dumps(data, indent=1))
