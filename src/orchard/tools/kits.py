"""The extra tools Offivelle Cluster installs for its models: a real browser and site crawl, any-file reading,
video transcripts and reading a code project.

Each is a free, open-source library installed into its own folder (like the chat and picture engines),
and runs in its own process through ``runner.py``. One tool breaking cannot break Offivelle Cluster or another
tool. Everything they open on the web is checked first: never this Mac, the cable or the home network.
"""

from __future__ import annotations

import json
import mimetypes
import os
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from orchard import config

RUNNER = Path(__file__).with_name("runner.py")


@dataclass(frozen=True)
class Kit:
    key: str
    label: str
    packages: tuple[str, ...]
    size: str
    after: tuple[tuple[str, ...], ...] = ()  # run with this kit's python after installing
    what: str = ""


KITS = {
    "browser": Kit("browser", "Real browser and site crawl", ("crawl4ai==0.9.5",), "about 800 MB",
                   after=(("-m", "playwright", "install", "--only-shell", "chromium"),),
                   what="Uses Crawl4AI and a Chromium browser (Playwright)."),
    "files": Kit("files", "Read any file", ("markitdown[docx,pptx,xlsx,xls,pdf,outlook]==0.1.9",), "about 250 MB",
                 what="Uses MarkItDown."),
    "video": Kit("video", "Video transcripts", ("yt-dlp==2026.10.26",), "about 15 MB",
                 what="Uses yt-dlp."),
    "code": Kit("code", "Read a code project", ("gitingest==0.3.1",), "about 20 MB",
                what="Uses Gitingest."),
}


def root() -> Path:
    return config.config_dir() / "engines" / "tools"


def folder(key: str) -> Path:
    return root() / key


def python(key: str) -> Path:
    return folder(key) / "bin" / "python"


def installed(key: str) -> bool:
    """Installed completely: the last step writes the marker, so a half-finished install does not count."""
    return (folder(key) / ".orchard-ok").is_file() and python(key).exists()


def status() -> dict:
    return {k: {"label": kit.label, "installed": installed(k), "size": kit.size, "what": kit.what}
            for k, kit in KITS.items()}


def _env(key: str) -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "VIRTUAL_ENV"))}
    env["PLAYWRIGHT_BROWSERS_PATH"] = str(folder("browser") / "browsers")  # kept inside Offivelle Cluster's folder
    env["CRAWL4_AI_BASE_DIRECTORY"] = str(folder("browser"))
    env["PATH"] = f"{folder(key) / 'bin'}:{env.get('PATH', '/usr/bin:/bin')}"
    return env


def install(key: str, *, run=subprocess.run, log=print) -> None:
    """Install one tool; raises RuntimeError with what went wrong."""
    kit = KITS[key]
    target = folder(key)
    (target / ".orchard-ok").unlink(missing_ok=True)
    target.parent.mkdir(parents=True, exist_ok=True)
    log(f"Installing {kit.label} ({kit.size})...")
    steps = [[config.uv_binary(), "venv", "--allow-existing", "--python", "3.12", str(target)],
             [config.uv_binary(), "pip", "install", "--python", str(python(key)), *kit.packages],
             *[[str(python(key)), *step] for step in kit.after]]
    for step in steps:
        if run(step, env=_env(key)).returncode != 0:
            raise RuntimeError(f"{kit.label} could not be installed (step: {' '.join(step[:4])})")
    target.mkdir(parents=True, exist_ok=True)
    (target / ".orchard-ok").write_text(" ".join(kit.packages))


def install_missing(*, run=subprocess.run, log=print) -> list[str]:
    """Install every tool not yet here; returns the ones that failed (the rest still work)."""
    failed = []
    for key in KITS:
        if installed(key):
            continue
        try:
            install(key, run=run, log=log)
        except (RuntimeError, OSError) as err:
            log(f"orchard: {err}")
            failed.append(key)
    return failed


def run_tool(key: str, command: str, args: dict, *, timeout: int = 180) -> dict:
    """Run one tool in its own process and return its answer; RuntimeError with the reason if it fails."""
    if not installed(key):
        raise RuntimeError(f"{KITS[key].label} is not installed on this Mac (Set up, Install what is missing)")
    try:
        done = subprocess.run([str(python(key)), "-I", str(RUNNER), command], input=json.dumps(args),
                              capture_output=True, text=True, timeout=timeout, env=_env(key), cwd=folder(key))
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"it took longer than {timeout} seconds") from None
    try:
        result = json.loads(done.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        tail = (done.stderr or "").strip().splitlines()[-1:] or ["no answer"]
        raise RuntimeError(f"the tool stopped: {tail[0][:300]}") from None
    if "error" in result:
        raise RuntimeError(result["error"])
    return result


# --- what models call -------------------------------------------------------------------------

def _public(url: str) -> str:
    """The URL, if it is a public web address; ValueError otherwise (same rule as reading a page)."""
    from orchard.tools import web

    url = str(url or "").strip()
    web._check(url, web._resolve)
    return url


def browse(url: str) -> dict:
    """{url, title, text} of one page, opened in a real browser (JavaScript runs)."""
    found = run_tool("browser", "crawl", {"url": _public(url), "max_pages": 1}, timeout=90)["pages"]
    page = found[0] if found else {"error": "nothing came back"}
    if page.get("error"):
        raise RuntimeError(f"the browser could not open it: {page['error']}")
    return page


def crawl(url: str, max_pages: int = 10, max_depth: int = 2, *, obey_robots: bool = True) -> list[dict]:
    """Up to ``max_pages`` pages of one site, following its links (never to other sites)."""
    args = {"url": _public(url), "max_pages": max(1, min(int(max_pages), 30)),
            "max_depth": max(1, min(int(max_depth), 3)), "obey_robots": obey_robots}
    return run_tool("browser", "crawl", args, timeout=300)["pages"]


DOCUMENT_TYPES = (".pdf", ".docx", ".doc", ".pptx", ".xlsx", ".xls", ".csv", ".epub", ".msg", ".rtf", ".odt")


def read_file(path: Path) -> dict:
    """{title, text} of a document on this Mac (called with files Offivelle Cluster was given, never ones a model names)."""
    return run_tool("files", "file", {"path": str(path)}, timeout=120)


def read_document(url: str) -> dict:
    """{url, title, text} of a document on the web: a PDF, Word or Excel file, a slide deck."""
    from orchard.tools import web

    final, kind, body = web.download(_public(url))
    suffix = Path(urlparse(final).path).suffix.lower()
    if suffix not in DOCUMENT_TYPES:
        suffix = mimetypes.guess_extension((kind or "").split(";")[0].strip()) or ".bin"
    with tempfile.TemporaryDirectory() as scratch:
        path = Path(scratch) / f"document{suffix}"
        path.write_bytes(body)
        found = read_file(path)
    return {"url": final, "title": found.get("title") or Path(urlparse(final).path).name, "text": found["text"]}


def transcript(url: str, language: str = "en") -> dict:
    """{title, channel, seconds, language, text}: what is said in a video, from its captions."""
    return run_tool("video", "video", {"url": _public(url), "language": (language or "en")[:12]}, timeout=120)


def code_project(url: str) -> dict:
    """{summary, tree, content} of a public code project (GitHub, GitLab, Codeberg...)."""
    url = _public(url)
    if urlparse(url).scheme != "https":
        raise ValueError("give the project's https:// address")
    if subprocess.run(["xcode-select", "-p"], capture_output=True).returncode != 0:
        raise RuntimeError("reading code projects needs git, from Apple's developer tools (run: xcode-select --install)")
    return run_tool("code", "code", {"url": url}, timeout=240)
