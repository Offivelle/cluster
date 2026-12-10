"""Run oMLX as the text engine: a child process that only this Mac can reach.

oMLX reads one model folder, so the engine is pointed at a "view": a folder of
links to every usable model on this Mac, wherever it is stored. It names a
model by its folder name, so a model "org/name" is linked as "org--name".
"""

from __future__ import annotations

import os
import secrets
import signal
import socket
import subprocess
import threading
import time
from pathlib import Path

import httpx

from orchard import config

# The release installed: engines/parts.py serves it, and its git pieces, as ready wheels.
PINNED = "omlx @ git+https://github.com/jundot/omlx@v0.7.3"
_REPO_ROOT = Path(__file__).resolve().parents[3]


def engine_id(name: str) -> str:
    return name.replace("/", "--", 1)


def model_name(engine_model_id: str) -> str:
    return engine_model_id.replace("--", "/", 1)


def find_binary(extra: list[Path] | None = None) -> Path | None:
    candidates = [config.config_dir() / "engines" / "omlx" / "bin" / "omlx"]
    candidates += extra if extra is not None else [_REPO_ROOT / ".engines" / "omlx" / "bin" / "omlx"]
    return next((p for p in candidates if p.is_file()), None)


def sync_view(view: Path, models) -> bool:
    """Make ``view`` hold exactly one link per usable model. Returns True if it changed."""
    wanted: dict[str, Path] = {}
    for m in models:
        if m.usable:
            wanted.setdefault(engine_id(m.name), Path(m.path))
    view.mkdir(parents=True, exist_ok=True)
    changed = False
    for entry in view.iterdir():
        if not entry.is_symlink():
            continue  # never touch anything we did not create
        target = wanted.get(entry.name)
        if target is None or os.readlink(entry) != str(target):
            entry.unlink()
            changed = True
    for name, target in wanted.items():
        link = view / name
        if not link.is_symlink():
            link.symlink_to(target)
            changed = True
    return changed


def command(binary: Path, view: Path, data: Path, port: int, key: str) -> list[str]:
    return [str(binary), "serve", "--model-dir", str(view), "--base-path", str(data),
            "--headless", "--host", "127.0.0.1", "--port", str(port), "--api-key", key]


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class EngineMissing(RuntimeError):
    """The chat engine is not on this Mac (yet)."""


class OmlxEngine:
    """Starts oMLX on first use, keeps its model view current, stops it on exit."""

    def __init__(self, binary: Path | None = None, home: Path | None = None) -> None:
        self.home = home or config.config_dir() / "engine"
        self.view = self.home / "view"
        self.binary = binary
        self.key = secrets.token_urlsafe(24)
        self.port = 0
        self.on_missing = None  # the service sets it: starts installing the engine, returns what to say
        self.process: subprocess.Popen | None = None
        self._lock = threading.Lock()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def running(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def _kill_stale(self) -> None:
        pidfile = self.home / "engine.pid"
        try:
            pid = int(pidfile.read_text())
            name = subprocess.run(["ps", "-o", "command=", "-p", str(pid)],
                                  capture_output=True, text=True).stdout
            if "omlx" in name:
                os.kill(pid, signal.SIGTERM)
        except (OSError, ValueError):
            pass

    def ensure(self, models) -> tuple[str, str]:
        """Engine address and key, with the view matching ``models``. Blocks while starting."""
        with self._lock:
            changed = sync_view(self.view, models)
            if not self.running():
                binary = self.binary or find_binary()
                if binary is None:
                    raise EngineMissing(self.on_missing() if self.on_missing else
                                        "the oMLX engine is not installed on this Mac "
                                        "(run: cluster engine install)")
                self._kill_stale()
                self.port = _free_port()
                log = (self.home / "engine.log").open("ab")
                self.process = subprocess.Popen(
                    command(binary, self.view, self.home / "data", self.port, self.key),
                    stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
                (self.home / "engine.pid").write_text(str(self.process.pid))
                self._wait_ready()
            elif changed:
                httpx.post(f"{self.url}/admin/api/reload", timeout=60,
                           headers={"Authorization": f"Bearer {self.key}"})
            return self.url, self.key

    def _wait_ready(self) -> None:
        deadline = time.time() + 90
        while time.time() < deadline:
            if not self.running():
                raise RuntimeError("the oMLX engine stopped while starting; see engine.log")
            try:
                if httpx.get(f"{self.url}/v1/models", timeout=2,
                             headers={"Authorization": f"Bearer {self.key}"}).status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.5)
        raise RuntimeError("the oMLX engine did not become ready in 90 seconds")

    def status(self) -> dict:
        """Which models are loaded in memory right now; empty when not running."""
        if not self.running():
            return {"running": False, "loaded": []}
        try:
            data = httpx.get(f"{self.url}/v1/models/status", timeout=5,
                             headers={"Authorization": f"Bearer {self.key}"}).json()
        except (httpx.HTTPError, ValueError):
            return {"running": True, "loaded": []}
        loaded = [model_name(m.get("id", "")) for m in data.get("models", [])
                  if m.get("loaded") or m.get("status") == "loaded"]
        return {"running": True, "loaded": loaded}

    def _model_call(self, name: str, action: str) -> None:
        if self.running():
            httpx.post(f"{self.url}/v1/models/{engine_id(name)}/{action}", timeout=300,
                       headers={"Authorization": f"Bearer {self.key}"})

    def unload(self, name: str) -> None:
        """Free the memory a model is using. Does nothing if it is not loaded."""
        self._model_call(name, "unload")

    def stop(self) -> None:
        with self._lock:
            if self.running():
                self.process.terminate()
                try:
                    self.process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    self.process.kill()
            self.process = None
