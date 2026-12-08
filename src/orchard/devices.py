"""Phones and other browsers paired with this Mac over Tailscale.

Pairing: the Mac shows a one-time link (as a QR code) that works for ten minutes. Opening it on the
phone gives that phone its own key in a cookie. Only a hash of each key is kept here, each phone can
be removed on its own, and the keys are accepted only from Tailscale addresses (see the daemon's guard).
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import threading
import time

from orchard import config

COOKIE = "orchard_device"
CODE_SECONDS = 600
KEY_DAYS = 400  # the longest a browser keeps a cookie
_lock = threading.Lock()


def _path():
    return config.config_dir() / "devices.json"


def _load() -> list[dict]:
    try:
        return json.loads(_path().read_text()).get("devices", [])
    except (OSError, ValueError, AttributeError):
        return []


def _save(items: list[dict]) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(".partial")
    fd = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as handle:
        json.dump({"devices": items}, handle, indent=1)
    partial.replace(path)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Pairing:
    """One-time pairing codes, kept in memory only: a restart cancels any that are open."""

    def __init__(self) -> None:
        self._codes: dict[str, float] = {}
        self._lock = threading.Lock()

    def new(self) -> str:
        code = secrets.token_urlsafe(24)
        with self._lock:
            now = time.time()
            self._codes = {c: t for c, t in self._codes.items() if t > now}
            self._codes[code] = now + CODE_SECONDS
        return code

    def use(self, code: str) -> bool:
        with self._lock:
            expires = self._codes.pop(code, None)
        return expires is not None and expires > time.time()


def name_from(user_agent: str) -> str:
    ua = user_agent or ""
    for marker, name in (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android phone"),
                         ("Macintosh", "Mac"), ("Windows", "Windows PC"), ("Linux", "Linux computer")):
        if marker in ua:
            return name
    return "Browser"


def add(name: str) -> tuple[str, dict]:
    token = secrets.token_urlsafe(32)
    device = {"id": secrets.token_hex(6), "name": name, "hash": _hash(token),
              "created": round(time.time()), "last_seen": round(time.time())}
    with _lock:
        items = _load()
        items.append(device)
        _save(items)
    return token, {k: v for k, v in device.items() if k != "hash"}


def check(token: str) -> dict | None:
    if not token:
        return None
    wanted = _hash(token)
    with _lock:
        items = _load()
        for device in items:
            if secrets.compare_digest(device.get("hash", ""), wanted):
                if time.time() - device.get("last_seen", 0) > 3600:  # note use at most hourly
                    device["last_seen"] = round(time.time())
                    _save(items)
                return {k: v for k, v in device.items() if k != "hash"}
    return None


def list_devices() -> list[dict]:
    with _lock:
        return [{k: v for k, v in d.items() if k != "hash"} for d in _load()]


def remove(device_id: str) -> bool:
    with _lock:
        items = _load()
        kept = [d for d in items if d.get("id") != device_id]
        if len(kept) == len(items):
            return False
        _save(kept)
    return True
