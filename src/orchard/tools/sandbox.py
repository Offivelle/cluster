"""Run a model's Python in a locked box: no network, no reading your home folder, writes only to a scratch folder.

Uses macOS's own sandbox (sandbox-exec). Each run gets a fresh scratch folder and a time limit.
"""

from __future__ import annotations

import os
import resource
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

MAX_OUTPUT = 20_000


def _profile(scratch: str) -> str:
    home = os.path.realpath(str(Path.home()))
    # Python itself may live inside the home folder (uv puts it there): allow reading only that.
    readable = {os.path.realpath(p) for p in (sys.prefix, sys.base_prefix, sys.exec_prefix)}
    allow_read = " ".join(f'(subpath "{p}")' for p in sorted(readable | {scratch}))
    # Only Python itself may be started: no shell, no osascript (which could steer other apps).
    pythons = " ".join(f'(literal "{p}")' for p in sorted({sys.executable, os.path.realpath(sys.executable)}))
    return f"""(version 1)
(allow default)
(deny process-exec)
(allow process-exec {pythons})
(deny appleevent-send)
(deny mach-lookup (global-name "com.apple.coreservices.launchservicesd") (global-name "com.apple.coreservices.appleevents"))
(deny network*)
(deny file-write*)
(allow file-write* (subpath "{scratch}") (literal "/dev/null"))
(deny file-read* (subpath "{home}"))
(allow file-read* {allow_read})
"""


def _limits() -> None:
    resource.setrlimit(resource.RLIMIT_FSIZE, (50_000_000, 50_000_000))
    resource.setrlimit(resource.RLIMIT_NOFILE, (256, 256))


def run(code: str, timeout: int = 30) -> dict:
    """{stdout, stderr, exit, timed_out}."""
    scratch = os.path.realpath(tempfile.mkdtemp(prefix="orchard-python-"))
    try:
        Path(scratch, "main.py").write_text(code)
        Path(scratch, "box.sb").write_text(_profile(scratch))
        env = {"PATH": "/usr/bin:/bin", "HOME": scratch, "TMPDIR": scratch, "MPLBACKEND": "Agg", "PYTHONIOENCODING": "utf-8"}
        try:
            done = subprocess.run(["/usr/bin/sandbox-exec", "-f", "box.sb", sys.executable, "-I", "main.py"], cwd=scratch,
                                  env=env, capture_output=True, text=True, timeout=timeout, preexec_fn=_limits)
            return {"stdout": done.stdout[-MAX_OUTPUT:], "stderr": done.stderr[-MAX_OUTPUT:], "exit": done.returncode,
                    "timed_out": False}
        except subprocess.TimeoutExpired as err:
            out = err.stdout.decode() if isinstance(err.stdout, bytes) else (err.stdout or "")
            return {"stdout": out[-MAX_OUTPUT:], "stderr": f"stopped after {timeout} seconds", "exit": -1, "timed_out": True}
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
