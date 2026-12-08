"""Tools chat models can use: web search and pages, a real browser and site crawl, documents and
files, video transcripts, code projects, memory, Python, and MCP connectors.

Each can be switched on or off in Settings. Only the Mac itself can change these settings, since a
connector runs a program of your choosing.
"""

from __future__ import annotations

import re

from orchard import config

DEFAULTS = {"web": True, "documents": True, "python": False, "mcp": True,
            "browser": True, "files": True, "video": True, "code": True, "memory": True,
            "obey_robots": True}  # a whole-site crawl follows the site's robots.txt unless switched off
NAME = re.compile(r"[A-Za-z0-9_-]{1,40}")
HIDDEN = "••••••"  # stands in for a connector's secret wherever settings leave the service


def settings() -> dict:
    data = config.load()
    chosen = data.get("tools") if isinstance(data.get("tools"), dict) else {}
    servers = [s for s in data.get("mcp_servers") or [] if isinstance(s, dict)]
    return {**{k: bool(chosen.get(k, v)) for k, v in DEFAULTS.items()},
            "searxng_url": data.get("searxng_url") or None, "firecrawl_url": data.get("firecrawl_url") or None,
            "mcp_servers": servers}


def public_settings() -> dict:
    """Settings for the page: connector secrets (tokens, keys) are never sent, only their names."""
    shown = settings()
    shown["mcp_servers"] = [s | {"env": {k: HIDDEN for k in (s.get("env") or {})}} for s in shown["mcp_servers"]]
    return shown


def change(body: dict) -> dict:
    """Apply a settings change; raises ValueError with a reason people can act on."""
    data = config.load()
    chosen = dict(data.get("tools") or {})
    for key in DEFAULTS:
        if key in body:
            chosen[key] = bool(body[key])
    data["tools"] = chosen
    if "searxng_url" in body:
        url = (body["searxng_url"] or "").strip().rstrip("/")
        if url and not re.fullmatch(r"https?://[^\s/]+(/[^\s]*)?", url):
            raise ValueError("the SearXNG address should look like http://localhost:8888")
        data["searxng_url"] = url or None
    if "firecrawl_url" in body:
        url = (body["firecrawl_url"] or "").strip().rstrip("/")
        if url and not re.fullmatch(r"https?://[^\s/]+(/[^\s]*)?", url):
            raise ValueError("the Firecrawl address should look like http://localhost:3002")
        data["firecrawl_url"] = url or None
    if "mcp_servers" in body:
        servers = []
        for s in body["mcp_servers"] or []:
            if not isinstance(s, dict) or not NAME.fullmatch(str(s.get("name") or "")):
                raise ValueError("each connector needs a short name: letters, digits, - and _")
            command, url = str(s.get("command") or "").strip(), str(s.get("url") or "").strip()
            if bool(command) == bool(url):
                raise ValueError(f"connector {s['name']}: give either a command or a link, not both")
            if url and not re.fullmatch(r"https?://\S+", url):
                raise ValueError(f"connector {s['name']}: the link should start with http:// or https://")
            env = s.get("env") if isinstance(s.get("env"), dict) else {}
            # A hidden value sent back from the page means "keep the secret already stored".
            before = next((old.get("env") or {} for old in data.get("mcp_servers") or []
                           if isinstance(old, dict) and old.get("name") == s["name"]), {})
            env = {str(k): (before.get(str(k), "") if v == HIDDEN else str(v)) for k, v in env.items()}
            servers.append({"name": s["name"], "command": command or None, "url": url or None,
                            "env": env, "enabled": bool(s.get("enabled", True))})
        if len({s["name"] for s in servers}) != len(servers):
            raise ValueError("two connectors have the same name")
        data["mcp_servers"] = servers
    config.save(data)
    return public_settings()
