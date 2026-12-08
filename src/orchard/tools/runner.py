"""Runs one tool inside that tool's own Python environment (stdlib only here, the tool's library there).

Offivelle Cluster starts it as ``<kit python> -I runner.py <command>`` with the arguments as JSON on stdin and
reads one JSON object from stdout: the result, or {"error": "..."}. A tool that crashes or leaks
memory takes only this process with it.

Every page a browser opens is checked: anything on this Mac, the cable between Macs or the home
network is refused, as is every scheme but http(s), data: and blob:. The browser reaches the web only
through a small proxy here that looks each name up once, checks the address and connects to that very
address, so a name that answers differently a moment later (DNS rebinding) cannot slip through.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import os
import re
import socket
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import urlparse

MAX_PAGE_CHARS = 12_000


def _public_host(host: str, cache: dict) -> bool:
    if host in cache:
        return cache[host]
    try:
        addresses = {info[4][0] for info in socket.getaddrinfo(host, None)}
        ok = bool(addresses) and all(ipaddress.ip_address(a.split("%")[0]).is_global for a in addresses)
    except (OSError, ValueError):
        ok = False
    cache[host] = ok
    return ok


def _global(address: str) -> bool:
    try:
        return ipaddress.ip_address(address.split("%")[0]).is_global
    except ValueError:
        return False


async def _checked_address(host: str) -> str:
    """The address to connect to for ``host``; ValueError if any of its addresses is not public."""
    infos = await asyncio.get_running_loop().getaddrinfo(host, None)
    addresses = [info[4][0] for info in infos]
    if not addresses or not all(_global(a) for a in addresses):
        raise ValueError(f"{host} is not a public address")
    return addresses[0]


async def _pipe(reader, writer) -> None:
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    except (ConnectionError, OSError):
        pass
    finally:
        writer.close()


async def _proxy_client(reader, writer) -> None:
    """One browser connection: HTTPS tunnels (CONNECT) and plain HTTP, only to checked public addresses."""
    try:
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 30)
        first, _, rest = head.partition(b"\r\n")
        method, target, version = first.decode("latin-1").split(" ", 2)
        if method == "CONNECT":
            host, _, port = target.rpartition(":")
            address = await _checked_address(host.strip("[]"))
            up_reader, up_writer = await asyncio.open_connection(address, int(port))
            writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
        else:
            parsed = urlparse(target)
            if parsed.scheme != "http" or not parsed.hostname:
                raise ValueError("only http and https")
            address = await _checked_address(parsed.hostname)
            up_reader, up_writer = await asyncio.open_connection(address, parsed.port or 80)
            path = (parsed.path or "/") + (f"?{parsed.query}" if parsed.query else "")
            # One request per connection, so a reused connection can never reach another, unchecked host.
            headers = [h for h in rest.split(b"\r\n") if h and not h.lower().startswith((b"connection:", b"proxy-connection:", b"keep-alive:"))]
            up_writer.write(f"{method} {path} {version}\r\n".encode("latin-1") + b"\r\n".join(headers + [b"Connection: close"]) + b"\r\n\r\n")
        await asyncio.gather(_pipe(reader, up_writer), _pipe(up_reader, writer))
    except Exception:  # refused or broken: the browser sees a failed request
        try:
            writer.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            await writer.drain()
        except (ConnectionError, OSError):
            pass
        writer.close()


async def start_proxy():
    """The checking proxy on a free port of this Mac's loopback; returns (server, port)."""
    server = await asyncio.start_server(_proxy_client, "127.0.0.1", 0)
    return server, server.sockets[0].getsockname()[1]


class _Proxied:
    """The checking proxy on its own thread, with this process's web traffic sent through it.

    For tools that make their own connections (yt-dlp, git, Gitingest): a redirect to this Mac or
    the home network is refused like any other request."""

    def __enter__(self):
        import threading

        ready = threading.Event()
        self.loop = asyncio.new_event_loop()

        def serve():
            asyncio.set_event_loop(self.loop)
            self.server, self.port = self.loop.run_until_complete(start_proxy())
            ready.set()
            self.loop.run_forever()

        self.thread = threading.Thread(target=serve, daemon=True)
        self.thread.start()
        ready.wait(10)
        url = f"http://127.0.0.1:{self.port}"
        for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
            os.environ[name] = url
        for name in ("NO_PROXY", "no_proxy"):
            os.environ.pop(name, None)
        self.url = url
        return self

    def __exit__(self, *exc):
        self.loop.call_soon_threadsafe(self.server.close)
        self.loop.call_soon_threadsafe(self.loop.stop)
        return False


def _guard():
    """A crawl4ai hook that refuses every request to a private address, redirects and sub-requests included."""
    cache: dict = {}

    async def route(route):
        url = route.request.url
        parsed = urlparse(url)
        if parsed.scheme in ("data", "blob"):
            return await route.continue_()
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            return await route.abort("blockedbyclient")
        ok = await asyncio.to_thread(_public_host, parsed.hostname, cache)
        return await (route.continue_() if ok else route.abort("blockedbyclient"))

    async def on_context(page, context, **kwargs):
        await context.route("**/*", route)
        return page

    return on_context


def _page_text(result) -> str:
    """The page's main text: menus, footers and link lists filtered out when that leaves enough."""
    markdown = getattr(result, "markdown", None)
    fit = getattr(markdown, "fit_markdown", None) or ""
    raw = getattr(markdown, "raw_markdown", None) or (markdown if isinstance(markdown, str) else "") or ""
    text = fit if len(fit) >= min(500, len(raw) // 4) else raw
    return re.sub(r"\n{3,}", "\n\n", str(text)).strip()


def _title(result) -> str:
    return str((getattr(result, "metadata", None) or {}).get("title") or "").strip()


async def _crawl(args: dict) -> dict:
    from crawl4ai import AsyncWebCrawler, BrowserConfig, CacheMode, CrawlerRunConfig
    from crawl4ai.content_filter_strategy import PruningContentFilter
    from crawl4ai.markdown_generation_strategy import DefaultMarkdownGenerator

    url = str(args["url"])
    pages = max(1, min(int(args.get("max_pages") or 1), 30))
    depth = max(0, min(int(args.get("max_depth") or 0), 3))
    options = {"cache_mode": CacheMode.BYPASS, "page_timeout": 30_000, "verbose": False,
               "check_robots_txt": bool(args.get("obey_robots")),
               "markdown_generator": DefaultMarkdownGenerator(content_filter=PruningContentFilter(),
                                                              options={"ignore_images": True})}
    if pages > 1:
        from crawl4ai.deep_crawling import BFSDeepCrawlStrategy

        options["deep_crawl_strategy"] = BFSDeepCrawlStrategy(max_depth=max(depth, 1), include_external=False,
                                                              max_pages=pages)
    proxy, port = await start_proxy()
    # "<-loopback>" sends even this Mac's own addresses through the proxy, which refuses them.
    browser = BrowserConfig(headless=True, verbose=False, proxy_config={"server": f"http://127.0.0.1:{port}"},
                            extra_args=["--proxy-bypass-list=<-loopback>"])
    try:
        async with AsyncWebCrawler(config=browser) as crawler:
            crawler.crawler_strategy.set_hook("on_page_context_created", _guard())
            found = await crawler.arun(url=url, config=CrawlerRunConfig(**options))
    finally:
        proxy.close()
    results = found if isinstance(found, list) else [found]
    out = []
    for result in results:
        if not getattr(result, "success", False):
            reason = str(getattr(result, "error_message", "") or "could not be opened")
            out.append({"url": getattr(result, "url", url), "error": reason[:300]})
            continue
        out.append({"url": getattr(result, "url", url), "title": _title(result),
                    "text": _page_text(result)[:MAX_PAGE_CHARS]})
    return {"pages": out}


def _file(args: dict) -> dict:
    from markitdown import MarkItDown

    result = MarkItDown(enable_plugins=False).convert(str(args["path"]))
    return {"title": str(getattr(result, "title", "") or ""), "text": str(result.text_content or "").strip()}


_VTT_TIME = re.compile(r"^\d{2}:\d{2}(:\d{2})?\.\d{3} --> ")


def vtt_text(vtt: str) -> str:
    """Plain spoken text from WebVTT subtitles: no timings, no tags, no lines repeated by auto-captions."""
    lines, last = [], None
    for raw in vtt.splitlines():
        line = raw.strip()
        if not line or line == "WEBVTT" or _VTT_TIME.match(line) or line.isdigit() or line.startswith(("Kind:", "Language:", "NOTE")):
            continue
        line = re.sub(r"<[^>]+>", "", line).strip()
        if line and line != last:
            lines.append(line)
            last = line
    return " ".join(lines)


def _video(args: dict) -> dict:
    import yt_dlp

    lang = str(args.get("language") or "en")
    with _Proxied() as proxy, tempfile.TemporaryDirectory() as folder:
        options = {"skip_download": True, "writesubtitles": True, "writeautomaticsub": True,
                   "subtitleslangs": list(dict.fromkeys([lang, "en"])), "subtitlesformat": "vtt",
                   "outtmpl": os.path.join(folder, "video.%(ext)s"), "quiet": True, "no_warnings": True,
                   "noplaylist": True, "allowed_extractors": ["default", "-generic"], "proxy": proxy.url}
        with yt_dlp.YoutubeDL(options) as ydl:
            info = ydl.extract_info(str(args["url"]), download=True)
        files = sorted(Path(folder).glob("*.vtt"), key=lambda p: (lang not in p.name, p.name))
        if not files:
            raise RuntimeError("this video has no captions or transcript to read")
        text = vtt_text(files[0].read_text(errors="replace"))
    return {"title": str(info.get("title") or ""), "channel": str(info.get("uploader") or info.get("channel") or ""),
            "seconds": info.get("duration"), "language": files[0].suffixes[-2].lstrip(".") if len(files[0].suffixes) > 1 else lang,
            "text": text}


def _code(args: dict) -> dict:
    from gitingest import ingest

    url, size = str(args["url"]), int(args.get("max_file_size") or 100_000)
    with _Proxied():  # git and Gitingest's own check go through the checking proxy
        try:
            summary, tree, content = ingest(url, max_file_size=size)
        except ValueError as err:  # GitHub sometimes refuses its existence check for a moment
            if "not found" not in str(err):
                raise
            time.sleep(2)
            summary, tree, content = ingest(url, max_file_size=size)
    return {"summary": summary, "tree": tree, "content": content}


COMMANDS = {"crawl": lambda a: asyncio.run(_crawl(a)), "file": _file, "video": _video, "code": _code}


def main() -> int:
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    real_stdout = sys.stdout
    sys.stdout = sys.stderr  # libraries that print must not spoil the one JSON line
    try:
        args = json.loads(sys.stdin.read() or "{}")
        if command not in COMMANDS:
            raise RuntimeError(f"unknown command {command!r}")
        result = COMMANDS[command](args)
    except Exception as err:  # reported to Offivelle Cluster, which tells the model
        result = {"error": (str(err) or type(err).__name__).strip().splitlines()[0][:500]}
    real_stdout.write(json.dumps(result))
    real_stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
