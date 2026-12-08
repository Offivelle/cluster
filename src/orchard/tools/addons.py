"""Optional add-ons that run in Docker, for people who already have it: SearXNG and Firecrawl.

Offivelle Cluster never installs Docker. SearXNG (a private search engine over 70+ engines) starts with one
click; Firecrawl (a crawler service) is several containers, so Offivelle Cluster uses one the person runs
from Firecrawl's own guide. Both are AGPL programs: Offivelle Cluster only talks to them over HTTP and ships
none of their code.
"""

from __future__ import annotations

import secrets
import shutil
import subprocess
import time
from pathlib import Path

import httpx

from orchard import config

SEARXNG_IMAGE = "searxng/searxng:latest"
SEARXNG_NAME = "orchard-searxng"
SEARXNG_PORT = 8888
FIRECRAWL_GUIDE = "https://docs.firecrawl.dev/contributing/self-host"

_DOCKER_PATHS = ("/usr/local/bin/docker", "/opt/homebrew/bin/docker",
                 "/Applications/Docker.app/Contents/Resources/bin/docker")


def docker() -> str | None:
    found = shutil.which("docker")
    return found or next((p for p in _DOCKER_PATHS if Path(p).exists()), None)


def docker_state(run=subprocess.run) -> str:
    """'running', 'stopped' (installed, but Docker Desktop is not open) or 'missing'."""
    binary = docker()
    if not binary:
        return "missing"
    try:
        ok = run([binary, "info", "--format", "{{.ServerVersion}}"], capture_output=True, text=True, timeout=15).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        ok = False
    return "running" if ok else "stopped"


def searxng_settings(folder: Path) -> Path:
    """SearXNG's settings with its JSON answers on (Offivelle Cluster reads those) and only this Mac allowed in."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "settings.yml"
    if not path.exists():
        path.write_text("use_default_settings: true\n"
                        "server:\n"
                        f"  secret_key: \"{secrets.token_hex(24)}\"\n"
                        "  limiter: false\n"
                        "  image_proxy: false\n"
                        "search:\n"
                        "  formats:\n    - html\n    - json\n")
    return path


def start_searxng(run=subprocess.run, wait=True) -> str:
    """Start SearXNG in Docker on this Mac only (127.0.0.1) and point Offivelle Cluster's search at it."""
    state = docker_state(run)
    if state != "running":
        raise RuntimeError("Docker is not installed on this Mac" if state == "missing"
                           else "Docker is installed but not running: open Docker Desktop, then try again")
    binary = docker()
    folder = config.config_dir() / "addons" / "searxng"
    searxng_settings(folder)
    run([binary, "rm", "-f", SEARXNG_NAME], capture_output=True, timeout=60)
    done = run([binary, "run", "-d", "--name", SEARXNG_NAME, "--restart", "unless-stopped",
                "-p", f"127.0.0.1:{SEARXNG_PORT}:8080", "-v", f"{folder}:/etc/searxng", SEARXNG_IMAGE],
               capture_output=True, text=True, timeout=900)
    if done.returncode != 0:
        raise RuntimeError(f"SearXNG did not start: {(done.stderr or '').strip()[-300:]}")
    url = f"http://127.0.0.1:{SEARXNG_PORT}"
    if wait:
        for _ in range(60):
            try:
                if httpx.get(url + "/search", params={"q": "orchard", "format": "json"}, timeout=5).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(1)
        else:
            raise RuntimeError("SearXNG started but does not answer yet; try again in a minute")
    data = config.load()
    data["searxng_url"] = url
    config.save(data)
    return url


def stop_searxng(run=subprocess.run) -> None:
    binary = docker()
    if binary:
        run([binary, "rm", "-f", SEARXNG_NAME], capture_output=True, timeout=60)
    data = config.load()
    if (data.get("searxng_url") or "").endswith(f":{SEARXNG_PORT}"):
        data["searxng_url"] = None
        config.save(data)


# --- Firecrawl -------------------------------------------------------------------------------

def _firecrawl(base: str, transport=None) -> httpx.Client:
    return httpx.Client(base_url=base.rstrip("/"), timeout=httpx.Timeout(120, connect=8), transport=transport)


def _page(row: dict, fallback: str) -> dict:
    meta = row.get("metadata") or {}
    return {"url": meta.get("sourceURL") or meta.get("url") or fallback, "title": str(meta.get("title") or ""),
            "text": str(row.get("markdown") or "").strip()[:12_000]}


def firecrawl_page(base: str, url: str, *, transport=None) -> dict:
    with _firecrawl(base, transport) as client:
        reply = client.post("/v1/scrape", json={"url": url, "formats": ["markdown"]})
    data = reply.json()
    if reply.status_code != 200 or not data.get("success"):
        raise RuntimeError(f"Firecrawl could not open it: {data.get('error') or reply.status_code}")
    return _page(data.get("data") or {}, url)


def firecrawl_crawl(base: str, url: str, max_pages: int, max_depth: int, *, transport=None,
                    sleep=time.sleep, patience: int = 240) -> list[dict]:
    with _firecrawl(base, transport) as client:
        reply = client.post("/v1/crawl", json={"url": url, "limit": max_pages, "maxDepth": max_depth,
                                                "scrapeOptions": {"formats": ["markdown"]}})
        data = reply.json()
        if reply.status_code != 200 or not data.get("id"):
            raise RuntimeError(f"Firecrawl did not start the crawl: {data.get('error') or reply.status_code}")
        for _ in range(patience // 2):
            state = client.get(f"/v1/crawl/{data['id']}").json()
            if state.get("status") == "completed":
                return [_page(row, url) for row in state.get("data") or []][:max_pages]
            if state.get("status") in ("failed", "cancelled"):
                raise RuntimeError(f"Firecrawl's crawl {state['status']}")
            sleep(2)
    raise RuntimeError("Firecrawl's crawl took too long")
