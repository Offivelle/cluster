"""Keys for apps and people, each with a name, usage counts, and a way to switch it off.

Only a fingerprint (SHA-256) of each key is stored; the key itself is shown
once, when it is created. An app key can use the AI routes (/v1/...) and
nothing else: it cannot manage models or Macs.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import threading
import time

from orchard import config

PREFIX = "orch_"
_lock = threading.Lock()


def _path():
    return config.config_dir() / "app-keys.json"


def _load() -> list[dict]:
    try:
        data = json.loads(_path().read_text())
    except (OSError, ValueError):
        return []
    return data if isinstance(data, list) else []


def _save(keys: list[dict]) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(keys, indent=1))
    path.chmod(0o600)


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def create(name: str) -> tuple[dict, str]:
    key = PREFIX + secrets.token_urlsafe(24)
    entry = {"id": secrets.token_hex(6), "name": name.strip()[:60] or "Unnamed", "hash": _hash(key),
             "created": time.time(), "last_used": None, "requests": 0}
    with _lock:
        keys = _load()
        keys.append(entry)
        _save(keys)
    return public(entry), key


def public(entry: dict) -> dict:
    return {k: v for k, v in entry.items() if k != "hash"}


def listing() -> list[dict]:
    return [public(e) for e in _load()]


def revoke(key_id: str) -> bool:
    with _lock:
        keys = _load()
        kept = [e for e in keys if e["id"] != key_id]
        _save(kept)
    return len(kept) != len(keys)


def check(key: str) -> dict | None:
    """The key's entry if it is valid; counts the use."""
    if not key.startswith(PREFIX):
        return None
    digest = _hash(key)
    with _lock:
        keys = _load()
        for entry in keys:
            if secrets.compare_digest(entry["hash"], digest):
                entry["requests"] += 1
                entry["last_used"] = time.time()
                _save(keys)
                return public(entry)
    return None
