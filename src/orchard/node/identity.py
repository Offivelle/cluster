"""How other Macs address this one."""

from __future__ import annotations

import subprocess


def local_url(port: int) -> str:
    """e.g. http://my-mac-mini.local:7420"""
    try:
        name = subprocess.run(["scutil", "--get", "LocalHostName"], capture_output=True,
                              text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        name = ""
    return f"http://{name or 'localhost'}.local:{port}"
