"""Live readings of this Mac: memory, GPU and CPU load, temperature and power, every second.

GPU load, temperature and power come from macmon (https://github.com/vladkens/macmon, MIT),
which reads Apple's own counters without administrator rights. Without macmon only memory
is reported, from the kernel. `cluster engine install readings` puts a pinned, checksum-verified
macmon release in Offivelle Cluster's own engines folder, so no Homebrew or administrator password is needed.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import subprocess
import tarfile
import threading
import time
from collections import deque
from pathlib import Path

import httpx

HISTORY = 120  # seconds of history kept for the small charts
MACMON_VERSION = "0.11.0"
MACMON_URL = ("https://github.com/vladkens/macmon/releases/download/"
              f"v{MACMON_VERSION}/macmon-v{MACMON_VERSION}-aarch64-apple-darwin.tar.gz")
MACMON_SHA256 = "51a3fc694f303fc6ad3904423be7c0437b3133b3359d2986b4066cbf5753c4f1"
_REPO_ROOT = Path(__file__).resolve().parents[3]
# Older copies last: the macmon bundled with EXO (0.7.0) reports impossible GPU temperatures on M2 Max.
_SEARCH = ("/opt/homebrew/bin/macmon", "/usr/local/bin/macmon",
           "/Applications/EXO.app/Contents/Resources/exo/_internal/macmon")
_CHARTED = ("gpu_percent", "cpu_percent", "ram_used", "power_watts", "temp")


def _own_copies() -> list[str]:
    from orchard import config
    return [str(config.config_dir() / "engines" / "macmon" / "macmon"), str(_REPO_ROOT / ".engines" / "macmon" / "macmon")]


def find_macmon(extra: list[str] | None = None) -> str | None:
    found = shutil.which("macmon")
    if found:
        return found
    for path in _own_copies() + (extra if extra is not None else list(_SEARCH)):
        if Path(path).is_file() and os.access(path, os.X_OK):
            return path
    return None


def install_macmon(engines: Path, *, url: str = MACMON_URL, sha256: str = MACMON_SHA256,
                   transport: httpx.BaseTransport | None = None) -> Path:
    """Download the pinned macmon release, check its SHA-256, and keep only the macmon program."""
    with httpx.Client(transport=transport, follow_redirects=True, timeout=120) as client:
        response = client.get(url)
        response.raise_for_status()
    data = response.content
    if hashlib.sha256(data).hexdigest() != sha256:
        raise ValueError("the macmon download does not match its expected checksum; nothing was installed")
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        member = next((m for m in tar.getmembers() if m.isfile() and m.name in ("macmon", "./macmon")), None)
        if member is None:
            raise ValueError("the macmon download has no macmon program in it")
        program = tar.extractfile(member).read()
    target = engines / "macmon" / "macmon"
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_suffix(".partial")
    partial.write_bytes(program)
    partial.chmod(0o755)
    partial.replace(target)
    return target


def _plausible(value) -> float | None:
    """A chip temperature in °C, or None for readings no running Mac can have (seen on M2 Max)."""
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return round(value, 1) if 15 <= value <= 130 else None


def parse_macmon(line: str) -> dict | None:
    try:
        data = json.loads(line)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    memory, temp = data.get("memory") or {}, data.get("temp") or {}
    gpu = data.get("gpu_usage") or [0, 0]
    sample = {
        "ram_used": memory.get("ram_usage"), "ram_total": memory.get("ram_total"),
        "swap_used": memory.get("swap_usage"),
        "gpu_percent": round(100 * float(gpu[1])) if len(gpu) > 1 else None,
        "cpu_percent": round(100 * float(data["cpu_usage_pct"])) if "cpu_usage_pct" in data else None,
        "gpu_temp": _plausible(temp.get("gpu_temp_avg")),
        "cpu_temp": _plausible(temp.get("cpu_temp_avg")),
        "power_watts": round(float(data.get("sys_power") or data.get("all_power") or 0), 1),
        "gpu_watts": round(float(data.get("gpu_power") or 0), 1),
    }
    # The chip's temperature is its hottest working sensor. An idle M2 Max GPU is powered down and its
    # sensor reads about 6 °C, which _plausible() drops, so the reading stays steady instead of jumping.
    real = [t for t in (sample["gpu_temp"], sample["cpu_temp"]) if t is not None]
    sample["temp"] = max(real) if real else None
    return {k: v for k, v in sample.items() if v is not None}


def basic_sample() -> dict:
    """Memory only, from the kernel, for Macs without macmon."""
    def sysctl(name: str) -> int:
        try:
            return int(subprocess.run(["sysctl", "-n", name], capture_output=True, text=True, timeout=5).stdout.strip())
        except (OSError, ValueError, subprocess.SubprocessError):
            return 0

    total = sysctl("hw.memsize")
    free_percent = sysctl("kern.memorystatus_level")
    return {"ram_total": total, "ram_used": int(total * (100 - free_percent) / 100) if free_percent else 0}


class Sampler:
    """Runs macmon in the background and keeps the latest reading and a short history."""

    def __init__(self, binary: str | None = "auto") -> None:
        self.binary = find_macmon() if binary == "auto" else binary
        self.latest: dict = {}
        self.history = {key: deque(maxlen=HISTORY) for key in _CHARTED}
        self.process: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._stopped = threading.Event()

    def add(self, sample: dict) -> None:
        with self._lock:
            self.latest = sample | {"at": time.time()}
            for key in _CHARTED:
                self.history[key].append(sample.get(key))

    def start(self) -> None:
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        while not self._stopped.is_set():
            if self.binary:
                try:
                    self.process = subprocess.Popen([self.binary, "pipe", "-i", "1000"], stdout=subprocess.PIPE,
                                                    stderr=subprocess.DEVNULL, text=True)
                    for line in self.process.stdout:
                        if self._stopped.is_set():
                            break
                        sample = parse_macmon(line)
                        if sample:
                            self.add(sample)
                except OSError:
                    self.binary = None
                if not self._stopped.wait(5):
                    continue  # macmon stopped: start it again
            else:
                self.add(basic_sample())
                self._stopped.wait(2)

    def snapshot(self) -> dict:
        with self._lock:
            return {"now": dict(self.latest), "history": {k: list(v) for k, v in self.history.items()},
                    "source": "macmon" if self.binary else "basic"}

    def stop(self) -> None:
        self._stopped.set()
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
