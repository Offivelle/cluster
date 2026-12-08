"""Web search (ddgs, or your own SearXNG) and reading pages, without ever touching your own network."""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urljoin, urlparse

import httpx

try:
    from ddgs import DDGS
except ImportError:  # pragma: no cover - installed with Offivelle Cluster
    DDGS = None

MAX_BYTES = 3_000_000
MAX_CHARS = 9000
_AGENT = "Mozilla/5.0 (Macintosh; Apple Silicon) Offivelle Cluster/1 (+local assistant)"


def search(query: str, max_results: int = 6, *, searxng_url: str | None = None,
           transport: httpx.BaseTransport | None = None) -> list[dict]:
    """Results as {title, url, snippet}. SearXNG if you run one, else ddgs (several engines, no account)."""
    query = query.strip()[:300]
    if not query:
        return []
    if searxng_url:
        with httpx.Client(transport=transport, timeout=15) as client:
            reply = client.get(searxng_url.rstrip("/") + "/search", params={"q": query, "format": "json"})
            reply.raise_for_status()
        rows = reply.json().get("results", [])[:max_results]
        return [{"title": r.get("title", ""), "url": r.get("url", ""), "snippet": r.get("content", "")} for r in rows]
    if DDGS is None:
        raise RuntimeError("web search is not installed")
    rows = _race(query, max_results)
    return [{"title": r.get("title", ""), "url": r.get("href", ""), "snippet": r.get("body", "")} for r in rows]


# Search engines block automated searches on and off, so several are asked at once and the first
# one with results wins: as fast as the fastest engine that works today.
ENGINES = ("bing", "duckduckgo", "brave", "mojeek", "yahoo", "google")


def _race(query: str, max_results: int) -> list[dict]:
    from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

    def ask(engine: str) -> list[dict]:
        try:
            return DDGS().text(query, max_results=max_results, backend=engine) or []
        except Exception:  # this engine is blocked or found nothing today; another may answer
            return []

    pool = ThreadPoolExecutor(max_workers=len(ENGINES))
    try:
        waiting = {pool.submit(ask, engine) for engine in ENGINES}
        while waiting:
            finished, waiting = wait(waiting, timeout=20, return_when=FIRST_COMPLETED)
            if not finished:
                break
            for future in finished:
                rows = future.result()
                if rows:
                    return rows
        return []
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


def _resolve(host: str) -> list[str]:
    """Every address of ``host``, IPv4 first (many networks have no IPv6 route), else as resolved."""
    found = list(dict.fromkeys(info[4][0] for info in socket.getaddrinfo(host, None)))
    return [a for a in found if ":" not in a] + [a for a in found if ":" in a]


def _check(url: str, resolve) -> str:
    """Only public web pages: never this Mac, the cable between Macs, or your home network.

    Returns the checked address, which is then used for the connection itself, so a second lookup
    cannot swap in a private address afterwards (DNS rebinding)."""
    return _check_all(url, resolve)[0]


def _check_all(url: str, resolve) -> list[str]:
    """Every address of the page's host, all checked; the first is the one to try first."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("only http and https pages can be read")
    try:
        addresses = resolve(parsed.hostname)
    except OSError as err:
        raise ValueError(f"{parsed.hostname} could not be found") from err
    for address in addresses:
        ip = ipaddress.ip_address(address.split("%")[0])
        if not ip.is_global:
            raise ValueError(f"{parsed.hostname} is on this Mac or a private network; Offivelle Cluster only reads public pages")
    if not addresses:
        raise ValueError(f"{parsed.hostname} could not be found")
    return list(addresses)


def _pinned(url: str, address: str) -> tuple[str, dict, dict]:
    """The same request, sent to the checked address, with the real name for the Host header and TLS."""
    parsed = urlparse(url)
    host = f"[{address}]" if ":" in address else address
    netloc = host + (f":{parsed.port}" if parsed.port else "")
    pinned = parsed._replace(netloc=netloc).geturl()
    headers = {"Host": parsed.hostname + (f":{parsed.port}" if parsed.port else "")}
    extensions = {"sni_hostname": parsed.hostname} if parsed.scheme == "https" else {}
    return pinned, headers, extensions


def _fetch(url: str, *, accept: str, max_bytes: int, resolve, transport, whole: bool = False):
    """(final url, content type, body) of a public address, checked again after every redirect.

    ``whole``: refuse a body larger than ``max_bytes`` instead of cutting it (a cut file is broken)."""
    with httpx.Client(transport=transport, timeout=httpx.Timeout(30, connect=8), follow_redirects=False,
                      headers={"User-Agent": _AGENT, "Accept": accept}) as client:
        for _ in range(6):
            addresses = _check_all(url, resolve)
            for i, address in enumerate(addresses):  # an address with no route (IPv6 on an IPv4 network): the next
                pinned, host_header, extensions = _pinned(url, address)
                request = client.build_request("GET", pinned, headers=host_header, extensions=extensions)
                try:
                    reply = client.send(request, stream=True)
                    break
                except httpx.ConnectError:
                    if i == len(addresses) - 1:
                        raise ValueError(f"{urlparse(url).hostname} could not be reached") from None
            try:
                if reply.is_redirect:
                    url = urljoin(url, reply.headers.get("location", ""))
                    continue
                if reply.status_code >= 400:
                    host = urlparse(url).hostname
                    reason = "refuses automated readers" if reply.status_code in (401, 403, 429) else f"answered {reply.status_code}"
                    raise ValueError(f"{host} {reason}; try another source")
                kind = reply.headers.get("content-type", "")
                body = b""
                for piece in reply.iter_bytes():
                    body += piece
                    if len(body) > max_bytes:
                        if whole:
                            raise ValueError(f"the file is larger than {max_bytes // 1_000_000} MB")
                        break
                return url, kind, body, reply.encoding
            finally:
                reply.close()
    raise ValueError("too many redirects")


DOWNLOAD_BYTES = 25_000_000


def download(url: str, *, resolve=_resolve, transport: httpx.BaseTransport | None = None) -> tuple[str, str, bytes]:
    """(final url, content type, bytes) of a public file such as a PDF, at most 25 MB."""
    final, kind, body, _ = _fetch(url, accept="*/*", max_bytes=DOWNLOAD_BYTES, resolve=resolve,
                                  transport=transport, whole=True)
    return final, kind, body


class NotText(ValueError):
    """The address is a file (a PDF, a Word document...), not a page."""


def read_page(url: str, *, resolve=_resolve, transport: httpx.BaseTransport | None = None) -> dict:
    """{url, title, text}: the readable text of a public page, checked again after every redirect."""
    import trafilatura

    url, kind, body, encoding = _fetch(url, accept="text/html,text/plain;q=0.9,*/*;q=0.5", max_bytes=MAX_BYTES,
                                       resolve=resolve, transport=transport)
    if not any(k in kind for k in ("text/html", "text/plain", "application/xhtml", "application/json")):
        raise NotText(f"this page is {kind or 'not text'}, which cannot be read as text")
    html = body.decode(encoding or "utf-8", "replace")
    if "html" in kind:
        text = trafilatura.extract(html, include_comments=False, include_tables=True, favor_recall=True) or ""
        meta = trafilatura.extract_metadata(html)
        title = (meta.title if meta and meta.title else "") or ""
    else:
        text, title = html, ""
    return {"url": url, "title": title.strip(), "text": " ".join(text.split())[:MAX_CHARS] if "html" not in kind else text.strip()[:MAX_CHARS]}
