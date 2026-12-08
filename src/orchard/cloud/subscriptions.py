"""Use the Claude Code and Codex apps the person installed and signed into themselves.

Only their own unmodified programs run, on their own Mac, from the dashboard.
The login is never read, stored, copied or offered to other apps. Each run
has no tools and starts in an empty folder, so it can only answer in text.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path

TOOLS = {"claude": "Claude Code", "codex": "Codex"}


def available() -> dict[str, bool]:
    return {tool: shutil.which(tool) is not None for tool in TOOLS}


def command(tool: str, prompt: str, out_file: Path) -> list[str]:
    if tool == "claude":
        # "--" ends the options, so a question starting with "-" is never read as one.
        return ["claude", "-p", "--output-format", "json", "--tools", "",
                "--no-session-persistence", "--", prompt]
    if tool == "codex":
        return ["codex", "exec", "-s", "read-only", "--skip-git-repo-check", "--ephemeral",
                "-o", str(out_file), "--", prompt]
    raise ValueError(f"unknown tool {tool}")


def parse(tool: str, stdout: str, out_file: Path) -> str:
    if tool == "claude":
        data = json.loads(stdout)
        if data.get("is_error"):
            raise RuntimeError(str(data.get("result") or "Claude Code reported an error"))
        return str(data.get("result") or "")
    return out_file.read_text() if out_file.is_file() else ""


def run(tool: str, prompt: str, timeout: int = 600) -> str:
    if tool not in TOOLS:
        raise ValueError(f"unknown tool {tool}")
    if shutil.which(tool) is None:
        raise RuntimeError(f"{TOOLS[tool]} is not installed on this Mac")
    with tempfile.TemporaryDirectory(prefix="orchard-") as folder:
        out_file = Path(folder) / "answer.txt"
        result = subprocess.run(command(tool, prompt, out_file), cwd=folder, capture_output=True,
                                text=True, timeout=timeout, stdin=subprocess.DEVNULL)
        try:
            answer = parse(tool, result.stdout, out_file)
        except (ValueError, OSError):
            answer = ""
        if result.returncode != 0 or not answer:
            lines = [l for l in (result.stderr or result.stdout).splitlines() if l.strip()]
            raise RuntimeError(f"{TOOLS[tool]} failed: " + (lines[-1] if lines else "no answer"))
        return answer
