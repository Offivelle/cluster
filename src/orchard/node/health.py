"""Heat and memory state of this Mac, from tools that need no administrator rights."""

from __future__ import annotations

import re
import subprocess


def parse_therm(text: str) -> dict:
    match = re.search(r"CPU_Speed_Limit\s*=\s*(\d+)", text)
    limit = int(match.group(1)) if match else 100
    return {"thermal": "normal" if limit >= 100 else "slowed down by heat", "cpu_speed_limit": limit}


def memory_state(pressure_level: int | None, free_percent: int | None) -> dict:
    names = {1: "normal", 2: "high", 4: "critical"}
    return {"memory_pressure": names.get(pressure_level, "unknown"), "memory_free_percent": free_percent}


def _sysctl_int(name: str) -> int | None:
    try:
        out = subprocess.run(["sysctl", "-n", name], capture_output=True, text=True, timeout=5).stdout
        return int(out.strip())
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def current() -> dict:
    try:
        therm = subprocess.run(["pmset", "-g", "therm"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        therm = ""
    return parse_therm(therm) | memory_state(
        _sysctl_int("kern.memorystatus_vm_pressure_level"), _sysctl_int("kern.memorystatus_level"))
