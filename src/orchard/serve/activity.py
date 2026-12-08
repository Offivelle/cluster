"""What this Mac's engine is doing right now: answers in progress, speed, time to first word."""

from __future__ import annotations

import json
import threading
import time
from collections import deque

CHARS_PER_TOKEN = 4  # engines send several tokens per streamed piece; text length gives a fair estimate


class Activity:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._running: dict[int, dict] = {}
        self._tokens: deque = deque()  # (time, count) for the last minute
        self._last: dict | None = None
        self._next = 0

    def start(self, model: str) -> int:
        with self._lock:
            self._next += 1
            self._running[self._next] = {"model": model, "started": time.time(), "first": None, "tokens": 0,
                                         "chars": 0, "exact": None, "speed": None, "partial": b""}
            return self._next

    def chunk(self, key: int, data: bytes) -> None:
        """Read streamed events: estimate tokens from the text, then use the engine's own count if it sends one."""
        with self._lock:
            record = self._running.get(key)
            if record is None:
                return
            lines = (record["partial"] + data).split(b"\n")
            record["partial"] = lines.pop()[-65536:]
            chars, usage = 0, None
            for line in lines:
                line = line.strip()
                if not line.startswith(b"data:") or line == b"data: [DONE]":
                    continue
                try:
                    event = json.loads(line[5:])
                except ValueError:
                    continue
                if not isinstance(event, dict):
                    continue
                usage = event.get("usage") or usage
                for choice in event.get("choices") or []:
                    delta = (choice or {}).get("delta") or {}
                    for field in ("content", "reasoning_content", "reasoning"):
                        if isinstance(delta.get(field), str):
                            chars += len(delta[field])
            now = time.time()
            if chars and record["first"] is None:
                record["first"] = now
            record["chars"] += chars
            before = record["tokens"]
            if usage and usage.get("completion_tokens"):
                record["exact"] = int(usage["completion_tokens"])
                record["speed"] = usage.get("generation_tokens_per_second")
            record["tokens"] = record["exact"] if record["exact"] is not None else round(record["chars"] / CHARS_PER_TOKEN)
            if record["tokens"] != before:
                self._tokens.append((now, record["tokens"] - before))

    def finish(self, key: int, body: bytes | None = None, *, answered: bool = True) -> None:
        """answered=False: the work was only loading a model, so it is not the "last answer"."""
        with self._lock:
            record = self._running.pop(key, None)
            if record is None or not answered:
                return
            if body and record["tokens"] == 0:  # a whole JSON answer rather than a stream
                try:
                    usage = json.loads(body).get("usage") or {}
                    record["tokens"] = int(usage.get("completion_tokens") or 0)
                    if record["tokens"]:
                        self._tokens.append((time.time(), record["tokens"]))
                except (ValueError, AttributeError):
                    pass
            end = time.time()
            first = record["first"] or end
            generating = max(end - first, 1e-6)
            self._last = {"model": record["model"], "tokens": record["tokens"],
                          "first_token_seconds": round(first - record["started"], 2),
                          "seconds": round(end - record["started"], 2),
                          "tokens_per_second": round(record["speed"]) if record["speed"] else
                          round(record["tokens"] / generating) if record["tokens"] > 1 else None}

    def snapshot(self) -> dict:
        now = time.time()
        with self._lock:
            while self._tokens and self._tokens[0][0] < now - 60:
                self._tokens.popleft()
            recent = sum(n for t, n in self._tokens if t >= now - 3)
            loading = [{"model": r["model"], "seconds": round(now - r["started"], 1)}
                       for r in self._running.values() if r["first"] is None]
            generating = [{"model": r["model"], "tokens": r["tokens"],
                           "tokens_per_second": round(r["tokens"] / max(now - r["first"], 1e-6))}
                          for r in self._running.values() if r["first"] is not None]
            return {"in_progress": len(self._running), "loading": loading, "generating": generating,
                    "tokens_per_second_now": round(recent / 3), "tokens_last_minute": sum(n for _, n in self._tokens),
                    "last": self._last}
