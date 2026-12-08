"""Run GGUF models (LM Studio and Ollama downloads) with llama.cpp's server, if installed.

One GGUF model runs at a time, started on first use and bound to this Mac only.
``install()`` fetches llama.cpp's official ready-made Mac build from its GitHub releases
into Offivelle Cluster's own engines folder (no Homebrew, no password), checked against the
checksum GitHub publishes for it.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import shutil
import subprocess
import tarfile
import tempfile
import threading
import time
from pathlib import Path

import httpx

from orchard.engines.omlx import _free_port


SYSTEM_PATHS = ("/opt/homebrew/bin/llama-server", "/usr/local/bin/llama-server")
RELEASES = "https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=10"
_MAC_BUILD = re.compile(r"llama-(b\d+)-bin-macos-arm64\.tar\.gz")


def install_dir() -> Path:
    from orchard import config

    return config.config_dir() / "engines" / "llama.cpp"


def _own_builds() -> list[Path]:
    """Offivelle Cluster's own copies, newest build first."""
    found = [p for p in install_dir().glob("b*/llama-server") if p.is_file()]
    return sorted(found, key=lambda p: int(p.parent.name[1:]) if p.parent.name[1:].isdigit() else 0, reverse=True)


def find_server() -> str | None:
    found = shutil.which("llama-server") or next((p for p in SYSTEM_PATHS if Path(p).is_file()), None)
    if found:
        return found
    own = _own_builds()
    return str(own[0]) if own else None


def pick_build(releases: list) -> dict | None:
    """The newest release with a Mac (Apple silicon) build that has a published checksum.

    llama.cpp publishes each numbered build (b12377, ...) as a GitHub "pre-release"; those
    are its normal builds, so only unfinished drafts are skipped.
    """
    for rel in releases if isinstance(releases, list) else []:
        if not isinstance(rel, dict) or rel.get("draft"):
            continue
        for asset in rel.get("assets") or []:
            m = _MAC_BUILD.fullmatch(str(asset.get("name", "")))
            digest = str(asset.get("digest") or "")
            if m and digest.startswith("sha256:") and len(digest) == 71:
                return {"tag": m.group(1), "url": asset["browser_download_url"],
                        "sha256": digest[7:], "size": asset.get("size") or 0}
    return None


def install(progress=None, transport=None) -> str:
    """Download and unpack llama.cpp's official Mac build; returns the llama-server path."""
    with httpx.Client(transport=transport, follow_redirects=True, timeout=httpx.Timeout(60, connect=15),
                      headers={"User-Agent": "orchard"}) as client:
        try:
            build = pick_build(client.get(RELEASES, headers={"Accept": "application/vnd.github+json"}).json())
        except (httpx.HTTPError, ValueError) as err:
            raise RuntimeError(f"could not ask GitHub for llama.cpp: {err}") from err
        if build is None:
            raise RuntimeError("GitHub has no Mac build of llama.cpp with a checksum right now; try again later")
        root = install_dir()
        root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=root, prefix=".download-") as tmp:
            archive = Path(tmp) / "llama.tar.gz"
            digest, done = hashlib.sha256(), 0
            try:
                with client.stream("GET", build["url"]) as reply, archive.open("wb") as out:
                    reply.raise_for_status()
                    total = int(reply.headers.get("content-length") or build["size"] or 0)
                    for chunk in reply.iter_bytes(1 << 20):
                        out.write(chunk)
                        digest.update(chunk)
                        done += len(chunk)
                        if progress:
                            progress(done, total)
            except httpx.HTTPError as err:
                raise RuntimeError(f"the llama.cpp download failed: {err}") from err
            if digest.hexdigest() != build["sha256"]:
                raise RuntimeError("the llama.cpp download does not match its published checksum; nothing was installed")
            unpacked = Path(tmp) / "unpacked"
            with tarfile.open(archive) as tar:
                tar.extractall(unpacked, filter="data")
            server = next(unpacked.rglob("llama-server"), None)
            if server is None:
                raise RuntimeError("the llama.cpp download has no llama-server in it")
            target = root / build["tag"]
            if target.exists():
                shutil.rmtree(target)
            server.parent.rename(target)
        for old in root.glob("b*"):
            if old.is_dir() and old != target:
                shutil.rmtree(old, ignore_errors=True)
    check = subprocess.run([str(target / "llama-server"), "--version"], capture_output=True, text=True, timeout=30)
    if check.returncode != 0:
        raise RuntimeError("llama.cpp was downloaded but does not start on this Mac: " + (check.stderr or "")[-200:])
    return str(target / "llama-server")


def mark_runnable(models: dict, server: str | None) -> dict:
    """In a model list (``/api/models``), GGUF models run when this Mac has llama.cpp."""
    for entry in [m for s in models.get("stores", []) for m in s.get("models", [])] + models.get("foreign", []):
        if entry.get("format") != "gguf":
            continue
        if server:
            entry.update(usable=True, reason="", engine="llama.cpp")
        else:
            entry["reason"] = "GGUF format: the Mac that has it needs llama.cpp to run it (press Install llama.cpp on the model's page)"
    return models


def weights_file(path: Path, source: str) -> Path | None:
    """The GGUF file to load for a model found by the scanner."""
    if source == "ollama":
        try:
            manifest = json.loads(Path(path).read_text())
        except (OSError, ValueError):
            return None
        for layer in manifest.get("layers", []):
            if layer.get("mediaType") == "application/vnd.ollama.image.model":
                digest = str(layer.get("digest", "")).replace(":", "-")
                blob = Path(path).parents[4] / "blobs" / digest  # manifests/<registry>/<ns>/<model>/<tag>
                return blob if blob.is_file() else None
        return None
    files = [f for f in Path(path).rglob("*.gguf") if not f.name.startswith("mmproj")]
    return max(files, key=lambda f: f.stat().st_size) if files else None


def command(server: str, gguf: Path, port: int, key: str, context: int = 8192) -> list[str]:
    return [server, "-m", str(gguf), "--host", "127.0.0.1", "--port", str(port), "--api-key", key,
            "-c", str(context), "--jinja"]


class GgufEngine:
    def __init__(self, launcher=subprocess.Popen) -> None:
        self.launcher = launcher
        self.process: subprocess.Popen | None = None
        self.loaded: str | None = None
        self.loaded_bytes = 0  # size of the model file it holds, for the memory check across engines
        self.port = 0
        self.key = secrets.token_urlsafe(24)
        self._lock = threading.Lock()

    def running(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def ensure(self, name: str, gguf: Path, log: Path) -> tuple[str, str]:
        with self._lock:
            if self.running() and self.loaded == name:
                return f"http://127.0.0.1:{self.port}", self.key
            self.stop_locked()
            server = find_server()
            if server is None:
                raise RuntimeError("GGUF models need llama.cpp (install it with: brew install llama.cpp)")
            self.port = _free_port()
            log.parent.mkdir(parents=True, exist_ok=True)
            self.process = self.launcher(command(server, gguf, self.port, self.key),
                                         stdout=log.open("ab"), stderr=subprocess.STDOUT, start_new_session=True)
            self.loaded = name
            self.loaded_bytes = gguf.stat().st_size if gguf.exists() else 0
            url = f"http://127.0.0.1:{self.port}"
            for _ in range(600):
                if not self.running():
                    raise RuntimeError(f"llama.cpp stopped while loading {name}; see {log}")
                try:
                    if httpx.get(f"{url}/health", timeout=2).status_code == 200:
                        return url, self.key
                except httpx.HTTPError:
                    pass
                time.sleep(0.5)
            raise RuntimeError(f"{name} did not finish loading in 5 minutes")

    def stop_locked(self) -> None:
        if self.running():
            self.process.terminate()
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.process.kill()
        self.process, self.loaded, self.loaded_bytes = None, None, 0

    def stop(self) -> None:
        with self._lock:
            self.stop_locked()

    def status(self) -> dict:
        return {"running": self.running(), "loaded": [self.loaded] if self.running() and self.loaded else []}
