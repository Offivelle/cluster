"""The web and reading tools models can call, in one place for Chat and for other apps (MCP).

Each tool is a JSON schema plus an async function that returns {text, summary, sources}. Only the
tools that are switched on in Settings and installed on this Mac are offered: small models choose
badly among many tools, so nothing is offered that cannot work.
"""

from __future__ import annotations

import asyncio
from urllib.parse import urlparse

from orchard.tools import addons, kits, memory, web


def _schema(name: str, description: str, properties: dict, required: list[str]) -> dict:
    return {"type": "function", "function": {"name": name, "description": description,
            "parameters": {"type": "object", "properties": properties, "required": required}}}


WEB_SEARCH = _schema("web_search", "Search the web. Use for anything recent, factual or that you are unsure of.",
                     {"query": {"type": "string", "description": "What to search for"}}, ["query"])
READ_PAGE = _schema("read_page", "Read a web page or an online document (PDF, Word, Excel, slides) as text, "
                    "such as a search result, to answer from it.", {"url": {"type": "string"}}, ["url"])
CRAWL_SITE = _schema("crawl_site", "Read several pages of one website by following its links, for questions "
                     "about a whole site (its docs, its products). Slower than read_page: use read_page for one page.",
                     {"url": {"type": "string", "description": "Where to start"},
                      "max_pages": {"type": "integer", "description": "1 to 30, default 10"}}, ["url"])
VIDEO_TRANSCRIPT = _schema("video_transcript", "Get what is said in a video (YouTube and most video sites) "
                           "from its captions, to summarise it or answer about it.",
                           {"url": {"type": "string"}, "language": {"type": "string", "description": "Language code, default en"}},
                           ["url"])
READ_CODE_PROJECT = _schema("read_code_project", "Read a public code project (a GitHub, GitLab or Codeberg "
                            "address): its file list and code, to explain it or answer about it.",
                            {"url": {"type": "string"}}, ["url"])
REMEMBER = _schema("remember", "Save one short fact the person wants you to keep for later chats, such as "
                   "their name, preferences or projects. Only when they ask you to remember something, "
                   "or clearly want it kept.", {"fact": {"type": "string"}}, ["fact"])

THIN_PAGE = 300  # fewer characters than this: the page is probably built by JavaScript


def _host(url: str) -> str:
    return urlparse(url).hostname or url


def build(allowed: dict, sources: list, *, web_on: bool = True, memory_on: bool = True, limit: int = 16_000,
          installed=kits.installed) -> dict:
    """``memory_on``: false for anyone but the Mac itself, so memories never leave it through a chat."""
    """{name: (schema, async call(args))} for the tools switched on and present on this Mac."""
    found: dict = {}
    browser = allowed.get("browser") and (installed("browser") or allowed.get("firecrawl_url"))

    def cite(page: dict) -> str:
        sources.append({"title": page.get("title") or page["url"], "url": page["url"]})
        return f"[{len(sources)}] {page.get('title', '')} ({page['url']})\n{page.get('text', '')[:limit]}"

    if allowed.get("web") and web_on:
        async def web_search(args):
            query = str(args.get("query") or "")
            rows = await asyncio.to_thread(web.search, query, searxng_url=allowed.get("searxng_url"))
            first, lines = len(sources), []
            for row in rows:
                sources.append({"title": row.get("title") or row.get("url"), "url": row.get("url")})
                lines.append(f"[{len(sources)}] {row.get('title', '')} ({row.get('url', '')})\n{row.get('snippet', '')}")
            return {"text": "\n\n".join(lines) or "No results.", "sources": sources[first:],
                    "summary": f"Searched the web for “{query}”, {len(rows)} results"}

        async def open_in_browser(url: str) -> dict:
            if allowed.get("firecrawl_url"):
                return await asyncio.to_thread(addons.firecrawl_page, allowed["firecrawl_url"], kits._public(url))
            return await asyncio.to_thread(kits.browse, url)

        async def read_page(args):
            url = str(args.get("url") or "")
            how = "Read"
            try:
                page = await asyncio.to_thread(web.read_page, url)
                if browser and len(page["text"]) < THIN_PAGE:  # a JavaScript page: open it in the real browser
                    page, how = await open_in_browser(url), "Opened in the browser"
            except web.NotText:
                if not (allowed.get("files") and installed("files")):
                    raise ValueError("this is a file, not a page; switch on Read any file in Settings to read it") from None
                page, how = await asyncio.to_thread(kits.read_document, url), "Read the document"
            except ValueError as err:
                if not browser or ("refuses" not in str(err) and "answered" not in str(err)):
                    raise
                page, how = await open_in_browser(url), "Opened in the browser"
            return {"text": cite(page), "sources": sources[-1:], "summary": f"{how} {_host(page['url'])}"}

        found["web_search"] = (WEB_SEARCH, web_search)
        found["read_page"] = (READ_PAGE, read_page)

        if browser:
            async def crawl_site(args):
                url = str(args.get("url") or "")
                pages = max(1, min(int(args.get("max_pages") or 10), 30))
                if allowed.get("firecrawl_url"):
                    rows = await asyncio.to_thread(addons.firecrawl_crawl, allowed["firecrawl_url"], kits._public(url), pages, 2)
                else:
                    rows = await asyncio.to_thread(kits.crawl, url, pages, 2, obey_robots=allowed.get("obey_robots", True))
                seen, good = set(), []
                for row in rows:
                    if not row.get("error") and row["url"] not in seen and row.get("text"):
                        seen.add(row["url"])
                        good.append(row)
                if not good:
                    problems = "; ".join(r["error"] for r in rows if r.get("error"))[:300]
                    raise ValueError(f"no pages could be read{': ' + problems if problems else ''}")
                share = max(1500, limit // len(good))
                first = len(sources)
                text = "\n\n".join(cite(page | {"text": page["text"][:share]}) for page in good)
                return {"text": text, "sources": sources[first:], "summary": f"Read {len(good)} pages of {_host(url)}"}
            found["crawl_site"] = (CRAWL_SITE, crawl_site)

        if allowed.get("video") and installed("video"):
            async def video_transcript(args):
                url = str(args.get("url") or "")
                got = await asyncio.to_thread(kits.transcript, url, str(args.get("language") or "en"))
                minutes = f", {round(got['seconds'] / 60)} min" if got.get("seconds") else ""
                page = {"url": url, "title": got.get("title") or url,
                        "text": f"Video by {got.get('channel') or 'unknown'}{minutes}. Transcript:\n{got['text']}"}
                return {"text": cite(page), "sources": sources[-1:], "summary": f"Got the transcript of “{page['title']}”"}
            found["video_transcript"] = (VIDEO_TRANSCRIPT, video_transcript)

        if allowed.get("code") and installed("code"):
            async def read_code_project(args):
                url = str(args.get("url") or "")
                got = await asyncio.to_thread(kits.code_project, url)
                head = f"{got['summary']}\n\nFiles:\n{got['tree']}\n\n"
                page = {"url": url, "title": urlparse(url).path.strip("/") or url,
                        "text": head + got["content"][:max(2000, limit - len(head))]}
                cut = len(got["content"]) > limit - len(head)
                return {"text": cite(page) + ("\n\n(The code was cut short: ask about specific files.)" if cut else ""),
                        "sources": sources[-1:], "summary": f"Read the code of {page['title']}"}
            found["read_code_project"] = (READ_CODE_PROJECT, read_code_project)

    if allowed.get("memory") and memory_on:
        async def remember(args):
            row = await asyncio.to_thread(memory.remember, str(args.get("fact") or ""))
            return {"text": f"Saved: {row['text']}", "summary": f"Remembered “{row['text']}”"}
        found["remember"] = (REMEMBER, remember)
    return found
